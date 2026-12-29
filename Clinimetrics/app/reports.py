import csv
import io
from collections import defaultdict
from datetime import date,timedelta
from typing import Literal

from fastapi import APIRouter,Request,HTTPException,Response
from .auth import identity, ok
from .database import connect
from .expenses import require


def snapshot(cur,actor,centers,start,end,category=None,origin=None,status="active"):
    if not centers or start>end or (end-start).days>3660 or start.year<1900:
        raise HTTPException(422)
    ids=sorted(set(centers))
    for cid in ids:
        require(cur,actor,cid)
    previous=start-timedelta(days=(end-start).days+1)
    marks=",".join(["%s"]*len(ids))
    cur.execute("SELECT UTC_TIMESTAMP(6)")
    cutoff=cur.fetchone()[0].isoformat()+"Z"
    cur.execute(f"""SELECT m.id,m.effective_date,c.code,k.name,h.name,m.origin,m.status,m.cut_amount,
                    m.payable,m.estimate,m.confirmed,m.description,m.external_ref,i.invoice_ref
                    FROM movements m JOIN centers c ON c.id=m.center_id JOIN categories k ON k.id=m.category_id
                    JOIN channels h ON h.id=m.channel_id LEFT JOIN integrations i ON i.movement_id=m.id
                    AND i.source_name='snw' WHERE m.center_id IN ({marks}) AND m.effective_date BETWEEN %s AND %s
                    AND (%s IS NULL OR m.category_id=%s) AND (%s IS NULL OR m.origin=%s)
                    AND m.status=%s ORDER BY m.effective_date,m.id""",
                (*ids,previous,end,category,category,origin,origin,status))
    groups={k:defaultdict(int) for k in ("daily","weekly","monthly","yearly","clinics","categories")}
    rows=[]
    prior=confirmed=pending=0
    for key,day,clinic,cat,channel,src,state,cut,due,estimate,real,description,ref,invoice in cur:
        amount=int(cut+due) if state=="active" else 0
        if day<start:
            prior+=amount
            continue
        if real is None:
            pending+=amount
        else:
            confirmed+=amount
        for name,label in zip(groups,(day.isoformat(),(day-timedelta(days=day.weekday())).isoformat(),
                                      day.strftime("%Y-%m"),str(day.year),clinic,cat)):
            groups[name][label]+=amount
        rows.append([key,day.isoformat(),clinic,cat,channel,src,state,int(cut),int(due),amount,
                     int(estimate) if estimate is not None else None,int(real) if real is not None else None,
                     description,ref,invoice])
    total=confirmed+pending
    return dict(cutoff=cutoff,start=start.isoformat(),end=end.isoformat(),previous_start=previous.isoformat(),
                filters=f"Centros {ids} · Categoría {category or 'todas'} · Origen {origin or 'todos'} · Estado {status}",
                total=total,previous=prior,confirmed=confirmed,pending=pending,groups=groups,rows=rows)


columns=["ID","Fecha","Clínica","Categoría","Canal","Origen","Estado","Pagado","Por pagar","Total",
         "Estimado","Confirmado","Descripción","Referencia","Factura"]


def sections(data):
    meta=[["Corte UTC",data["cutoff"]],["Inicio",data["start"]],["Fin",data["end"]],["Filtros",data["filters"]],
          ["Confirmado",data["confirmed"]],["Estimación pendiente",data["pending"]],["Total CLP",data["total"]],
          ["Inicio anterior",data["previous_start"]],["Total anterior",data["previous"]],
          ["Variación CLP",data["total"]-data["previous"]]]
    result={"Resumen":[["Concepto","Valor"],*meta]}
    for title,key in (("Consolidado","daily"),("Clínicas","clinics"),("Categorías","categories")):
        result[title]=[[title,"Total CLP"],*map(list,data["groups"][key].items())]
    result["Movimientos"]=[columns,*data["rows"]]
    result["SNW"]=[columns,*[r for r in data["rows"] if r[5]=="snw"]]
    for i,clinic in enumerate(data["groups"]["clinics"],1):
        result[f"Centro {i}"]=[columns,*[r for r in data["rows"] if r[2]==clinic]]
    return result


def is_money(header, column, value):
    # El resumen combina fechas, filtros y montos en la misma columna.
    return isinstance(value, int) and (column == 1 if len(header) == 2 else 7 <= column <= 11)


def format_clp(value):
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,}".replace(",", ".")


def csv_cell(header, column, value):
    if is_money(header, column, value):
        return format_clp(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export(data,fmt):
    tables=sections(data)
    buf=io.BytesIO()
    if fmt=="csv":
        text=io.StringIO()
        writer=csv.writer(text,delimiter=";")
        for title,rows in tables.items():
            if title.startswith("Centro ") or title=="SNW":
                continue
            writer.writerow([title])
            for row in rows:
                writer.writerow([csv_cell(rows[0], i, v) for i, v in enumerate(row)])
        return text.getvalue().encode("utf-8-sig"),"text/csv"
    if fmt=="xlsx":
        import xlsxwriter
        with xlsxwriter.Workbook(buf,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False}) as book:
            book.set_properties({"author":"CliniMetrics","title":"CliniMetrics · Gastos en CLP"})
            head=book.add_format({"bold":True,"bg_color":"#0F2933","font_color":"#FFFFFF"})
            money=book.add_format({"num_format":'"$"#,##0;-"$"#,##0;"$"0'})
            for title,rows in tables.items():
                sheet=book.add_worksheet(title)
                sheet.freeze_panes(1,0)
                sheet.set_column(0,len(rows[0])-1,19)
                if len(rows[0])==2:
                    sheet.set_column(1,1,85 if title=="Resumen" else 32)
                else:
                    sheet.set_column(7,11,32)
                    sheet.set_column(12,12,42)
                sheet.write_row(0,0,rows[0],head)
                for y,row in enumerate(rows[1:],1):
                    for x,value in enumerate(row):
                        sheet.write(y,x,value,money if is_money(rows[0],x,value) else None)
                if len(rows)>1:sheet.autofilter(0,0,len(rows)-1,len(rows[0])-1)
        return buf.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4,landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import SimpleDocTemplate,Paragraph,LongTable,TableStyle,Spacer
    from xml.sax.saxutils import escape
    doc=SimpleDocTemplate(buf,pagesize=landscape(A4),leftMargin=32,rightMargin=32,topMargin=32,bottomMargin=32)
    story=[]
    styles=getSampleStyleSheet()
    story.append(Paragraph("CliniMetrics · Gastos en CLP",styles["Title"]))
    for title,rows in tables.items():
        if title.startswith("Centro ") or len(rows)<2:continue
        story.append(Paragraph(title,styles["Heading2"]))
        indices=[1,2,3,5,7,8,9,10,11] if len(rows[0])>2 else [0,1]
        widths=[165,585] if len(indices)==2 else [72,66,96,65,92,92,92,92,92]
        content=[]
        for row in rows:
            cells=[]
            for i,width in zip(indices,widths):
                value=row[i]
                style=styles["BodyText"]
                if is_money(rows[0],i,value):
                    value=format_clp(value)
                    # Mantener cada importe en una sola línea incluso en las columnas de detalle.
                    size=min(style.fontSize,(width-13)/stringWidth(value,style.fontName,1))
                    style=ParagraphStyle("CLP",parent=style,fontSize=size,alignment=TA_RIGHT)
                cells.append(Paragraph(escape(str(value if value is not None else "—")),style))
            content.append(cells)
        table=LongTable(content,colWidths=widths,repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#dbeafe")),
                                   ("VALIGN",(0,0),(-1,-1),"TOP"),("LINEBELOW",(0,0),(-1,-1),.3,colors.lightgrey)]))
        story.extend([table,Spacer(1,10)])
    doc.build(story)
    return buf.getvalue(),"application/pdf"


def routes(cfg):
    router=APIRouter()

    @router.get("/api/centers/{center}/reports")
    def report(center:int,start:date,end:date,request:Request,all_centers:bool=False,category:int|None=None,
               origin:str|None=None,status:Literal["active","void"]="active",
               fmt:Literal["json","xlsx","pdf","csv"]="json"):
        with connect(cfg) as db,db.cursor() as cur:
            cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
            actor,_=identity(cur,request)
            require(cur,actor,center)
            ids=[center]
            if all_centers:
                cur.execute("""SELECT center_id FROM memberships m JOIN centers c ON m.center_id=c.id
                               WHERE m.user_id=%s AND c.active""",(actor,))
                ids=[r[0] for r in cur]
            data=snapshot(cur,actor,ids,start,end,category,origin,status)
        if fmt=="json":
            data["rows"]=len(data["rows"])
            for group in data["groups"].values():
                for k,v in group.items():group[k]=str(v)
            for k in ("confirmed","pending","total","previous"):data[k]=str(data[k])
            return ok(data)
        raw,mime=export(data,fmt)
        return Response(raw,media_type=mime,headers={"Cache-Control":"no-store",
            "Content-Disposition":f'attachment; filename="gastos-{start}-{end}.{fmt}"'})
    return router
