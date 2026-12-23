"""讀官方繁中目錄。僅匯入本文明列台灣活動時段的公告。"""
import concurrent.futures
import datetime as dt
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.request import urlopen
from urllib.parse import urljoin, urlsplit

INDEX = 'https://pokemongo.com/zh-Hant/news'
OUT = Path(__file__).resolve().parents[1] / 'dist/data/verified-events.json'

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()
        self.title = ''
        self.paragraphs = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and a.get('property') == 'og:title':
            self.title = a.get('content','').split(' — Pokémon GO')[0].strip()
        if tag == 'p':
            self.current = []
        if tag == 'a':
            u = urlsplit(urljoin(INDEX, a.get('href') or ''))
            m = re.fullmatch(r'/(?:zh[-_]Hant/)?news/([a-z0-9-]+)/?', u.path)
            if m and u.netloc in ('www.pokemongo.com','pokemongo.com'):
                self.links.add(INDEX + '/' + m[1])

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == 'p' and self.current is not None:
            self.paragraphs.append(''.join(self.current).strip())
            self.current = None

def read(url):
    with urlopen(url, timeout=25) as res:
        if urlsplit(res.url).hostname not in ('pokemongo.com','www.pokemongo.com') or res.headers.get_content_type() != 'text/html':
            raise ValueError('來源異常')
        raw = res.read(4000001)
        if len(raw)>4000000:
            raise ValueError('公告過大')
    page = Page()
    page.feed(raw.decode('utf-8'))
    return page

DATE = r'(\d{4})年(\d{1,2})月(\d{1,2})日'
TIME = r'(\d{1,2}):(\d{2})'
PERIOD = re.compile('台灣時間'+DATE+TIME+'[～~至](?:'+DATE+')?'+TIME)
def event(url):
    p = read(url)
    periods = [m for line in p.paragraphs if (m := PERIOD.fullmatch(re.sub(r'\s+','',line)))]
    if len(periods)!=1 or not p.title or any('延期' in s or '取消活動' in s for s in [p.title,*p.paragraphs]):
        return None
    y,m,d,h,i,y2,m2,d2,h2,i2 = periods[0].groups()
    zone = dt.timezone(dt.timedelta(hours=8))
    def stamp(parts):
        return dt.datetime(*map(int,parts),tzinfo=zone)
    start,end = stamp((y,m,d,h,i)),stamp((y2 or y,m2 or m,d2 or d,h2,i2))
    if end <= start: return None
    return dict(id=url.rsplit('/',1)[-1], source=url, title=p.title, start=start.isoformat(),end=end.isoformat(),
                kind='社群日' if '社群日' in p.title else '活動',sourceType='官方公告',summary='',pokemon=[])

if __name__=='__main__':
    links = read(INDEX).links
    if not 1<=len(links)<=80: raise ValueError('目錄格式異常')
    old = json.loads(OUT.read_text())['records'] if OUT.exists() else []
    records = {r['source']:r for r in old}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        verified = [r for r in pool.map(event,sorted(links)) if r]
    if not verified: raise ValueError('未確認任何活動，保留舊檔')
    records.update((r['source'],r) for r in verified)
    temp=OUT.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(checked=dt.datetime.now(dt.timezone.utc).isoformat(),records=list(records.values())),ensure_ascii=False))
    temp.replace(OUT)
    print('官方目錄',len(links),'可確認時段',len(verified))
