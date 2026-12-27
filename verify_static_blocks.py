"""真实 Edge 静态fixture对照；无公网，不能外推任意CSS或JS渲染。"""
from playwright.sync_api import sync_playwright
from tests.test_static_blocks import HTML
from public_web import Article
from ports.web.web_session import TextBlocks
with sync_playwright() as p:
    browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
    page=browser.new_page()
    page.route('**/*',lambda route:route.abort())
    page.set_content(HTML)
    assert page.get_by_text("Hidden fake Python",exact=False).count()==1
    assert not page.get_by_text("Hidden fake Python",exact=False).is_visible()
    assert not page.get_by_text("CSS fake Python",exact=False).is_visible()
    assert not page.get_by_text("Closed fake Python",exact=False).is_visible()
    assert page.get_by_text("Visible Python reference",exact=False).is_visible()
    for parser in (Article(),TextBlocks()):
        parser.feed(HTML);parser.flush()
        lines=parser.lines if isinstance(parser,TextBlocks) else [s for t,s in parser.blocks if t=="p"]
        assert len(lines)==4 and not any("fake" in t or "Suffix" in t for t in lines)
        print(type(parser).__name__,len(lines),"contiguous excerpts; no hidden fake claims")
    print("Real Edge fixture confirms declared hidden/CSS/closed details invisible and visible target present; static extraction no network; no rendered visibility claim for arbitrary CSS.")
    browser.close()
