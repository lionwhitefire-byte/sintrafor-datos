"""Download public SINTRAFOR records through the existing Worker."""
import json, time, urllib.request, urllib.parse, datetime, pathlib, re
BASE="https://sintrafor-bridge.lionwhitefire.workers.dev/"
FAMILIES=["mantenimiento","electricidad","mecanica","energia","todas"]
out=pathlib.Path("datos");out.mkdir(exist_ok=True)
now=lambda:datetime.datetime.now(datetime.timezone.utc).isoformat()
deadline=time.monotonic()+22*60
def get(params,attempts=2,timeout=65):
    url=BASE+"?"+urllib.parse.urlencode(params)
    for attempt in range(attempts):
        if time.monotonic()+timeout>deadline: raise TimeoutError("Presupuesto de consulta agotado")
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"SINTRAFOR-course-monitor/1.0"}),timeout=timeout) as r:
                data=json.load(r)
            if not isinstance(data,dict) or data.get("error") or data.get("estado")=="error":
                raise ValueError(str(data)[:300])
            return data
        except Exception:
            if attempt==attempts-1: raise
            time.sleep(8*(attempt+1))
def save(name,data):
    temp=out/(name+".tmp")
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temp.replace(out/name)
def family(key):
    records={}; seen=set(); pages=[]; errors=[]; totals=set(); ids=set(); pending=set(); start=1
    while start is not None:
        if start in seen or len(seen)>=100: raise ValueError("Paginacion circular o limite excedido")
        seen.add(start)
        try:
            d=get({"familia":key,"inicio":start})
        except Exception as e:
            errors.append({"pagina":start,"error":str(e)});break
        rows=d.get("cursos"); count=d.get("identificadores_detectados"); total=d.get("total_anunciado")
        if not isinstance(rows,list) or type(count) is not int or count<0 or d.get("inicio_pagina")!=start:
            raise ValueError("Estructura de listado incorrecta")
        if type(total) is int: totals.add(total)
        for item in d.get("errores") or []:
            if isinstance(item,dict) and re.fullmatch(r"[A-Fa-f0-9]{32}",str(item.get("id",""))):
                ident=item["id"].upper();ids.add(ident);pending.add(ident)
        if d.get("errores") or len(rows)!=count or d.get("fichas_recuperadas")!=len(rows):
            errors.append({"pagina":start,"error":"Fichas incompletas","detalle":d.get("errores")})
        if not rows and total!=0: errors.append({"pagina":start,"error":"Pagina vacia no confirmada"})
        for row in rows:
            ident=row.get("id","").upper()
            if not re.fullmatch(r"[A-F0-9]{32}",ident) or not row.get("expediente") or not row.get("curso"):
                errors.append({"pagina":start,"error":"Ficha invalida"});continue
            if ident in records: errors.append({"pagina":start,"error":"ID duplicado entre paginas","id":ident})
            records[ident]=row;ids.add(ident);pending.discard(ident)
        pages.append({"inicio":start,"total":total,"ids":count,"fichas":len(rows)})
        nxt=d.get("siguiente_pagina")
        if nxt is not None and (type(nxt) is not int or nxt<=start): raise ValueError("Pagina siguiente invalida")
        start=nxt
        time.sleep(1)
    if len(totals)!=1 or len(records)!=next(iter(totals),-1):
        errors.append({"error":"Total anunciado no coincide o no verificable","totales":sorted(totals),"recuperados":len(records)})
    return {"familia":key,"completa":not errors,"paginas":pages,"errores":errors,"ids_detectados":sorted(ids),"ids_pendientes":sorted(pending),"cursos":list(records.values())}

# Read the public catalogue independently of detail pages. Failure is explicit.
from html.parser import HTMLParser
import unicodedata
ORIGIN="https://sintrafor.asturias.es/sintrafor/maparecursos.nsf/SearchForm?OpenForm&Query=FIELD+form+contains+recurso&Start={}&Count=100&Area=FORMACION"
class CatalogParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]; self.rows=[]; self.text=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="tr":
            self.stack.append({"cells":[],"cell":None,"id":None,"state":"","anchor":False,"title":[]})
        if not self.stack: return
        r=self.stack[-1]
        if tag=="td": r["cells"].append([]); r["cell"]=r["cells"][-1]
        if tag=="a":
            m=re.search(r"RecursosFormacion/([a-fA-F0-9]{32})",a.get("href",""),re.I)
            if m: r["id"]=m.group(1).upper();r["anchor"]=True
        if tag=="img":
            t=a.get("title","")
            if "Preinscripci" in t: r["state"]=t
    def handle_data(self,data):
        self.text.append(data)
        if self.stack:
            r=self.stack[-1]
            if r["cell"] is not None: r["cell"].append(data)
            if r["anchor"]: r["title"].append(data)
    def handle_endtag(self,tag):
        if not self.stack: return
        r=self.stack[-1]
        if tag=="a": r["anchor"]=False
        if tag=="td": r["cell"]=None
        if tag=="tr":
            self.stack.pop()
            if r["id"]:
                c=[" ".join(" ".join(x).split()) for x in r["cells"]]
                title=" ".join(" ".join(r["title"]).split())
                if len(c)>=7 and title and c[0].isdigit():
                    self.rows.append({"id":r["id"],"numero":int(c[0]),"curso":title,"titulacion":c[2],"colectivo":c[3],"concejo":c[4],"horas":c[5],"inicio":c[6],"estado_listado":r["state"] or "Sin estado publicado"})
def parse_catalog(body):
    p=CatalogParser();p.feed(body)
    t=" ".join(" ".join(p.text).split())
    m=re.search(r"Hay\s+(\d+)\s+cursos?\s+que satisfacen su criterio de b.squeda:\s*del\s+(\d+)\s+al\s+(\d+)",t,re.I)
    if not m: raise ValueError("Sin contador verificable del listado")
    total,first,last=map(int,m.groups())
    rows=p.rows
    if len(rows)!=last-first+1 or [r["numero"] for r in rows]!=list(range(first,last+1)) or len({r["id"] for r in rows})!=len(rows):
        raise ValueError("Contador, numeracion o unicidad no coincide con filas")
    return total,first,last,rows
def direct_catalog():
    records=[]; start=1; total=None; pages=[]
    try:
        while start is not None and len(pages)<20:
            url=ORIGIN.format(start)
            with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"text/html","User-Agent":"SINTRAFOR-course-monitor/1.0"}),timeout=15) as r:
                body=r.read(4000000).decode(r.headers.get_content_charset() or "utf-8",errors="replace")
            n,first,last,rows=parse_catalog(body)
            if first!=start or (total is not None and total!=n): raise ValueError("Paginacion o total cambiante")
            total=n
            pages.append({"inicio":first,"fin":last,"total":n,"url":url})
            records.extend(rows)
            start=last+1 if last<n else None
        complete=total is not None and len(records)==total and len({r["id"] for r in records})==total
        return {"fuente":"SINTRAFOR listado directo","consulta_utc":now(),"completa":complete,"total_anunciado":total,"paginas":pages,"filas":records}
    except Exception as e:
        return {"fuente":"SINTRAFOR listado directo","consulta_utc":now(),"completa":False,"total_anunciado":total,"paginas":pages,"filas":records,"error":str(e)}
def norm(value):
    return " ".join(re.sub(r"[^a-z0-9 ]"," ",unicodedata.normalize("NFKD",str(value)).encode("ascii","ignore").decode().lower()).split())
def fingerprint(row):
    # Provisional identity only: if fields are missing or ambiguous never merge.
    fields=(norm(row.get("curso","")),norm(row.get("concejo","")),str(row.get("inicio","")),re.sub(r"\D","",str(row.get("horas",""))))
    return "|".join(fields) if all(fields) else ""
def read_json(path,default):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError: return default

started=now(); results=[]; records={}; errors=[]
catalog=direct_catalog()
save("listado-ultima-consulta.json",catalog)
if catalog["completa"]:
    previous=read_json(out/"listado-ultimo-completo.json",{})
    old_rows={}; new_rows={}
    for row in previous.get("filas",[]):
        k=fingerprint(row)
        if k: old_rows.setdefault(k,[]).append(row)
    for row in catalog["filas"]:
        k=fingerprint(row)
        if k: new_rows.setdefault(k,[]).append(row)
    catalog["cambios"]=[]
    for k,rows in new_rows.items():
        prev=old_rows.get(k,[])
        if len(rows)==len(prev)==1:
            if rows[0]["estado_listado"]!=prev[0]["estado_listado"]:
                catalog["cambios"].append({"tipo":"estado","antes":prev[0],"despues":rows[0]})
        elif not prev:
            catalog["cambios"].append({"tipo":"nueva_huella_o_reprogramacion","fila":rows[0]})
    for k,rows in old_rows.items():
        if k not in new_rows: catalog["cambios"].append({"tipo":"ya_no_visible_o_reprogramacion","filas":rows})
    save("listado-ultima-consulta.json",catalog)
    save("listado-ultimo-completo.json",catalog)

for key in FAMILIES:
    try:
        f=family(key)
        for row in f.pop("cursos"): records[row["id"].upper()]=row
        results.append(f)
    except Exception as e:
        results.append({"familia":key,"completa":False,"error":str(e)})
    time.sleep(2)
# Retry individual failed records without downloading the whole page again.
# Durable queue: a failed listing must not erase the unresolved IDs from earlier runs.
# Seed restored from the actual 2026-12-10 snapshot (commit 4db55c5).
seed=set(["0BE3C69846811F90C1258EC9000B4211","2B1D102A40214358C1258EC9000B4394","33DF5B40FB812D08C1258EC9000B4436","B6179B5D5119335CC1258EC9000B45D3","C5FD4614C4FB3CB0C1258EC9000B429A","D6D9562B7E896F26C1258EC9000B444C","DD6F5344D3DB6286C1258EC9000B43DA"])
queue_path=out/"pendientes.json"
queue={}
if queue_path.exists():
    queue=json.loads(queue_path.read_text(encoding="utf-8"))
    if not isinstance(queue,dict): raise ValueError("Cola persistente invalida")
else:
    queue={i:{"primera_deteccion":"2026-12-10","intentos":0} for i in seed}
for i in {i for f in results for i in f.get("ids_pendientes",[])}:
    queue.setdefault(i,{"primera_deteccion":started[:10],"intentos":0})
for i in records: queue.pop(i,None)
if catalog["completa"]:
    # Select relevant titles only for expensive detailed lookups; all titles remain saved.
    for row in catalog["filas"]:
        i=row["id"]
        if i not in records and re.search(r"mantenimiento|mecan|automat|neum[aá]tic|hidr[aá]ulic|e[oó]lic|soldad|tuber|refriger|robot|ciberseguridad|variador|instrument",row["curso"],re.I):
            queue.setdefault(i,{"primera_deteccion":started[:10],"intentos":0,"titulo_listado":row["curso"]})
# A historical identifier is not necessarily a course missing now.
# Keep historical entries but do not spend the daily budget on them if a
# current verified full catalogue supplies a different set of IDs.
current_ids={x["id"] for x in catalog["filas"]} if catalog["completa"] else set()
observed_ids={i for f in results for i in f.get("ids_detectados",[])}
pending=sorted(queue,key=lambda i:(i not in current_ids,i not in observed_ids,queue[i].get("ultimo_intento",""),i))
if catalog["completa"]:
    pending=[i for i in pending if i in current_ids]
else:
    # First prioritize IDs observed this run, then a small rotating historical sample.
    pending=[i for i in pending if i in observed_ids]+[i for i in pending if i not in observed_ids][:5]
reintentos=[]
for ident in pending:
    if time.monotonic()+65>deadline:
        reintentos.append({"id":ident,"error":"Presupuesto agotado; pendiente"});continue
    queue[ident]["ultimo_intento"]=now()
    queue[ident]["intentos"]=queue[ident].get("intentos",0)+1
    try:
        d=get({"id":ident},attempts=1)
        row=d.get("ficha",d)
        if not isinstance(row,dict) or str(row.get("id","")).upper()!=ident or not row.get("expediente") or not row.get("curso"):
            raise ValueError("Respuesta individual no validada")
        records[ident]=row
        queue.pop(ident,None)
        reintentos.append({"id":ident,"recuperado":True})
    except Exception as e:
        reintentos.append({"id":ident,"error":str(e)})
    time.sleep(2)
# Preserve original errors. Recovered records are usable but not proof of complete coverage.
complete=all(f["completa"] for f in results)
# Compare union against the unfiltered catalog, not just individual family totals.
allfam=next((x for x in results if x["familia"]=="todas"),{})
expected=allfam.get("paginas",[{}])[0].get("total") if allfam.get("paginas") else None
if expected!=len(records): complete=False;errors.append("El total general no coincide con la union de IDs")
# Do not count details retrieved today with a stale server date as current.
from zoneinfo import ZoneInfo
today=datetime.datetime.now(ZoneInfo("Europe/Madrid")).strftime("%d/%m/%Y")
fresh_records={i:r for i,r in records.items() if r.get("fecha_servidor")==today}
if catalog["completa"]:
    complete=current_ids.issubset(fresh_records)
else:
    complete=complete and len(fresh_records)==len(records)
if not complete: errors.append("Cobertura de fichas actuales no confirmada")
current_missing=sorted(current_ids-set(fresh_records)) if catalog["completa"] else None

snapshot={"fuente":"SINTRAFOR via Cloudflare Worker","inicio_consulta_utc":started,"fin_consulta_utc":now(),"completa":complete,"total_unicos":len(records),"familias":results,"reintentos_individuales":reintentos,"ids_pendientes":sorted(queue),"ids_pendientes_actuales":current_missing,"ids_historicos_no_conciliados":sorted(set(queue)-current_ids) if catalog["completa"] else None,"listado_completo":catalog["completa"],"total_listado":len(catalog["filas"]),"fichas_fecha_servidor_actual":len(fresh_records),"listado":catalog,"errores":errors,"cursos":sorted(records.values(),key=lambda x:x["id"])}
save("pendientes.json",queue)
save("ultima-consulta.json",snapshot)
# Preserve latest nonempty snapshot separately, never promote it as current on a failed run.
if records: save("ultima-con-fichas.json",snapshot)
if complete: save("ultima-completa.json",snapshot)
print(json.dumps({k:v for k,v in snapshot.items() if k!="cursos"},ensure_ascii=False))
