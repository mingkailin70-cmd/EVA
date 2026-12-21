"""Explicit manual fallback: constructing links never performs I/O."""
from html import escape
from urllib.parse import urlencode
from p3_web import normalize_query

def manual_links(query):
    q=normalize_query(query)
    if not q: return ""
    recipes=(
        ("在百度打开搜索","https://www.baidu.com/s","wd"),
        ("在 B 站打开搜索","https://search.bilibili.com/all","keyword"),
    )
    links=[]
    for label,base,key in recipes:
        url=base+"?"+urlencode({key:q})
        links.append(f'<li><a href="{escape(url,quote=True)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">{label}</a></li>')
    return '<section><p>以下是手动搜索入口，不是检索结果。点击才会向该平台发送已确认的搜索词。</p><ul>'+''.join(links)+'</ul></section>'
