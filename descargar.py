"""Download public SINTRAFOR records through the existing Worker."""
import json, time, urllib.request, urllib.parse, datetime, pathlib, re
BASE="https://sintrafor-bridge.lionwhitefire.workers.dev/"
FAMILIES=["todas","mantenimiento","electricidad","mecanica","energia"]
out=pathlib.Path("datos");out.mkdir(exist_ok=True)
now=lambda:datetime.datetime.now(datetime.timezone.utc).isoformat()
def get(params):
    url=BASE+"?"+urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"SINTRAFOR-course-monitor/1.0"}),timeout=120) as r:
                data=json.load(r)
            if not isinstance(data,dict) or data.get("error") or data.get("estado")=="error":
                raise ValueError(str(data)[:300])
            return data
        except Exception:
            if attempt==2: raise
            time.sleep(3*(attempt+1))
def save(name,data):
    temp=out/(name+".tmp")
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temp.replace(out/name)
def family(key):
    records={}; seen=set(); pages=[]; errors=[]; totals=set(); start=1
    while start is not None:
        if start in seen or len(seen)>=100: raise ValueError("Paginacion circular o limite excedido")
        seen.add(start)
        d=get({"familia":key,"inicio":start})
        rows=d.get("cursos"); count=d.get("identificadores_detectados"); total=d.get("total_anunciado")
        if not isinstance(rows,list) or type(count) is not int or count<0 or d.get("inicio_pagina")!=start:
            raise ValueError("Estructura de listado incorrecta")
        if type(total) is int: totals.add(total)
        if d.get("errores") or len(rows)!=count or d.get("fichas_recuperadas")!=len(rows):
            errors.append({"pagina":start,"error":"Fichas incompletas","detalle":d.get("errores")})
        if not rows and total!=0: errors.append({"pagina":start,"error":"Pagina vacia no confirmada"})
        for row in rows:
            ident=row.get("id","").upper()
            if not re.fullmatch(r"[A-F0-9]{32}",ident) or not row.get("expediente") or not row.get("curso"):
                errors.append({"pagina":start,"error":"Ficha invalida"});continue
            if ident in records: errors.append({"pagina":start,"error":"ID duplicado entre paginas","id":ident})
            records[ident]=row
        pages.append({"inicio":start,"total":total,"ids":count,"fichas":len(rows)})
        nxt=d.get("siguiente_pagina")
        if nxt is not None and (type(nxt) is not int or nxt<=start): raise ValueError("Pagina siguiente invalida")
        start=nxt
        time.sleep(1)
    if len(totals)!=1 or len(records)!=next(iter(totals),-1):
        errors.append({"error":"Total anunciado no coincide o no verificable","totales":sorted(totals),"recuperados":len(records)})
    return {"familia":key,"completa":not errors,"paginas":pages,"errores":errors,"cursos":list(records.values())}
started=now(); results=[]; records={}; errors=[]
for key in FAMILIES:
    try:
        f=family(key)
        for row in f.pop("cursos"): records[row["id"].upper()]=row
        results.append(f)
    except Exception as e:
        results.append({"familia":key,"completa":False,"error":str(e)})
    time.sleep(2)
complete=all(f["completa"] for f in results)
# Compare union against the unfiltered catalog, not just individual family totals.
allfam=next((x for x in results if x["familia"]=="todas"),{})
expected=allfam.get("paginas",[{}])[0].get("total") if allfam.get("paginas") else None
if expected!=len(records): complete=False;errors.append("El total general no coincide con la union de IDs")
snapshot={"fuente":"SINTRAFOR via Cloudflare Worker","inicio_consulta_utc":started,"fin_consulta_utc":now(),"completa":complete,"total_unicos":len(records),"familias":results,"errores":errors,"cursos":sorted(records.values(),key=lambda x:x["id"])}
save("ultima-consulta.json",snapshot)
if complete: save("ultima-completa.json",snapshot)
print(json.dumps({k:v for k,v in snapshot.items() if k!="cursos"},ensure_ascii=False))
