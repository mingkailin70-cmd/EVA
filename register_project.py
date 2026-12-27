"""可信本机登记入口。仅在用户明确批准具体目录时运行；不由 Agent/model 调用。"""
from pathlib import Path
import argparse,sys,re,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_projects import LocalProjects
from project_files import Refused
def main():
 p=argparse.ArgumentParser(description='EVA 本机项目目录登记（只读有界 UTF8 TXT/MD 与静态 DOCX 正文）')
 p.add_argument('--index',required=True,help='明确指定本机项目索引SQLite，不使用其他数据库')
 p.add_argument('--session',required=True,help='从当前对话工作台取得的登记会话码')
 p.add_argument('--name',required=True)
 p.add_argument('--ocr-image',help='单张明确批准的非敏感PNG文件名（不自动扫描其他图片）')
 p.add_argument('--choose-csv',action='store_true',help='本机选择并单独确认一个 CSV（默认关闭）')
 p.add_argument('--csv-file',help='明确批准一个 UTF-8 CSV 文件')
 p.add_argument('--csv-sha256',help='原始 CSV 文件 SHA-256')
 p.add_argument('--xlsx-file',help='明确批准一个静态 XLSX 文件名，不自动扫描表格')
 p.add_argument('--pptx-file',help='仅批准一个 PPTX 文件名')
 p.add_argument('--pptx-table',action='store_true',help='另行批准指定可见页的普通矩形静态表格文字，默认关闭')
 p.add_argument('--pptx-slide',type=int,help='原始页序号（从 1 开始，隐藏页计入序号但不可选）')
 p.add_argument('--pptx-sha256',help='原文件 SHA-256，64 位小写十六进制')
 p.add_argument('--xlsx-sheet',help='明确批准该 XLSX 中一个可见工作表名')
 p.add_argument('--ocr-pdf',help='单个明确授权的非敏感静态PDF文件名')
 p.add_argument('--pdf-pages',help='明确授权页范围，例如 2 或 1-3；最多3页')
 g=p.add_mutually_exclusive_group(required=True);g.add_argument('--directory');g.add_argument('--choose',action='store_true')
 args=p.parse_args()
 if args.choose_csv and (os.environ.get('EVA_NATIVE_CSV_PICKER')!='1' or args.csv_file is not None or args.csv_sha256 is not None):
  p.error('本机 CSV 选择默认关闭，且不能与显式 CSV 范围参数混用')
 csv_grant=None
 if args.csv_file is not None or args.csv_sha256 is not None:
  from project_csv import grant_ok
  csv_grant={"name":args.csv_file,"sha256":args.csv_sha256}
  if not grant_ok(csv_grant):p.error("CSV 需同时提供文件名和原始 SHA-256")
 pptx_grant=None
 provided=[args.pptx_file is not None,args.pptx_slide is not None,args.pptx_sha256 is not None]
 if args.pptx_table and (os.environ.get("EVA_PPTX_TABLE_KB")!="1" or not all(provided)):p.error("PPTX表格模式默认关闭，且需完整文件、页和SHA")
 if any(provided):
  from project_pptx import grant_ok
  pptx_grant={"name":args.pptx_file,"slide":args.pptx_slide,"sha256":args.pptx_sha256}
  if args.pptx_table:pptx_grant["tables"]=True
  if not all(provided) or not grant_ok(pptx_grant):p.error("PPTX 须同时提供文件名、页码和完整 SHA-256")
 xlsx_grant=None
 if bool(args.xlsx_file)!=bool(args.xlsx_sheet):p.error('XLSX 文件名和工作表名须同时明确提供')
 if args.xlsx_file:
  from project_xlsx import grant_ok
  xlsx_grant={'name':args.xlsx_file,'sheet':args.xlsx_sheet}
  if not grant_ok(xlsx_grant):p.error('XLSX 文件名或工作表名不合法')
 pdf_grant=None
 if bool(args.ocr_pdf)!=bool(args.pdf_pages):p.error('PDF文件和页范围必须同时明确提供')
 if args.ocr_pdf:
  match=re.fullmatch(r'([1-9][0-9]?)(?:-([1-9][0-9]?))?',args.pdf_pages)
  if not match:p.error('PDF页范围格式错误')
  first=int(match[1]);last=int(match[2] or match[1])
  pdf_grant={'name':args.ocr_pdf,'first':first,'last':last}
  from pdf_ocr import grant_ok
  if not grant_ok(pdf_grant):p.error('单个PDF文件名、最多3页且连续1-32页')

 directory=args.directory
 if args.choose:
  import tkinter as tk
  from tkinter import filedialog
  app=tk.Tk();app.withdraw()
  try:directory=filedialog.askdirectory(title='EVA：选择明确授权读取的项目目录',mustexist=True)
  finally:app.destroy()
  if not directory:return
 expected=str(Path(directory).absolute())
 print('此操作登记整个顶层目录中符合条件的 TXT、MD 和 DOCX 正文。CSV 需另外批准。不递归、不联网、不改原文件。')
 print(expected)
 if input('再次输入上方完整路径确认登记：').strip()!=expected:
  print('已取消，未登记。');return
 if args.ocr_image:
  print('仅处理这张明确授权、非敏感的 PNG；OCR可能误识别、没有置信度，不会被视为事实。图片变更须重新登记。')
  if input('再次输入文件名确认本张图片OCR：').strip()!=args.ocr_image:print('未批准图片，取消登记。');return
 if pdf_grant:
  confirm=pdf_grant['name']+':'+str(pdf_grant['first'])+'-'+str(pdf_grant['last'])
  print('仅渲染明确授权静态PDF指定页，识别可能有误、不提供置信度，不执行PDF脚本/链接/附件。')
  if input('再次输入文件名及页范围 '+confirm+' 确认：').strip()!=confirm:print('未批准PDF页，取消登记。');return
 if xlsx_grant:
  confirm=xlsx_grant['name']+':'+xlsx_grant['sheet']
  print('仅索引明确批准的可见工作表字面值；跳过公式及错误缓存，数值保持存储原值，不读取其他工作表正文。')
  if input('再次输入文件名:工作表名确认 XLSX：').strip()!=confirm:print('未批准表格范围，不登记。');return
 if csv_grant:
  confirm=f"{args.csv_file}:{args.csv_sha256}"
  print("只读取指定 UTF-8 CSV 的字面值，保留物理行列位置；不执行公式，不自动导出；文件变化需重新明确批准。")
  if input("再次输入 文件名:SHA-256 确认：").strip()!=confirm:
   print("未批准 CSV 范围，未登记。");return
 if pptx_grant:
  confirm=f"{args.pptx_file}:{args.pptx_slide}:{args.pptx_sha256}"
  if args.pptx_table:
   confirm+=":tables"
   print("另行批准同一指定页的简单矩形非隐藏图形框表格静态文字/XML位置；不读取备注、图片、复杂表格，不判断渲染可见性。文件变化需重新批准。")
  else:print("只索引这页普通文本框的静态文字，不解析备注、图片或表格，不判断实际渲染可见性。文件变化须重新批准。")
  print(confirm)
  if input("再次输入 文件名:页码:SHA-256:tables 确认：" if args.pptx_table else "再次输入 文件名:页码:SHA-256 确认：").strip()!=confirm:
   print("未批准幻灯片范围，不登记。");return
 try:
  options=dict(ocr_names=(args.ocr_image,) if args.ocr_image else (),pdf_grant=pdf_grant,xlsx_grant=xlsx_grant,pptx_grant=pptx_grant)
  if args.choose_csv:
   from native_csv_register import native_csv_register
   key=native_csv_register(lambda:LocalProjects(args.index),args.session,args.name,expected,**options)
   if key is None:print('未批准 CSV 范围，未登记。');return
  else:key=LocalProjects(args.index).register(args.session,args.name,expected,csv_grant=csv_grant,**options)
 except Refused as e:
  print('登记拒绝，未建立该项目索引：'+str(e));raise SystemExit(2) from None
 print('已登记项目：'+key+'。返回工作台刷新已登记项目。')
if __name__=='__main__':main()

