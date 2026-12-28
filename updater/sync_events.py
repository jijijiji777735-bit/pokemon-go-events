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
        self.sections = {}
        self.heading = ''
        self.cover = ''
        self.title = ''
        self.paragraphs = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and a.get('property') == 'og:title':
            self.title = a.get('content','').split(' — Pokémon GO')[0].strip()
        if tag == 'meta' and a.get('property') == 'og:image':
            image = a.get('content', '')
            if urlsplit(image).scheme == 'https' and urlsplit(image).hostname == 'lh3.googleusercontent.com':
                self.cover = image
        if tag == 'br' and self.current is not None:
            self.current.append('\n')
        if tag in ('p','li','h2','h3'):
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
        if tag in ('p','li','h2','h3') and self.current is not None:
            value = ''.join(self.current).strip()
            if tag.startswith('h'):
                self.heading = value
            else:
                self.paragraphs.append(value)
                self.sections.setdefault(self.heading, []).append(value)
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
    changed_schedule = any(word in p.title for word in ('取消','延期')) or any(
        phrase in line for line in p.paragraphs for phrase in ('活動取消','取消活動','活動延期','活動將延期'))
    periods = list(dict.fromkeys(m.groups() for m in periods))
    if not p.title or not periods:
        return dict(source=url, scheduleReview=True) if changed_schedule else None
    zone = dt.timezone(dt.timedelta(hours=8))
    windows = []
    for y,m,d,h,i,y2,m2,d2,h2,i2 in periods:
        def stamp(parts):
            return dt.datetime(*map(int,parts),tzinfo=zone)
        start,end = stamp((y,m,d,h,i)),stamp((y2 or y,m2 or m,d2 or d,h2,i2))
        if end <= start: return None
        windows.append(dict(start=start.isoformat(),end=end.isoformat()))
    debuts = []
    groups = {}
    facts = {}
    for heading, lines in p.sections.items():
        if not heading: continue
        if '首度登場' in heading:
            for line in lines:
                for match in re.finditer(r'首度登場的(異色)?「([^」]+)」',line):
                    name = match.group(2)
                    route = re.search(r'透過「([^」]+)」遇見',line)
                    entry = dict(name=name, shiny=bool(match.group(1)) or '異色' in heading,
                                 method=route.group(1) if route else None)
                    if entry not in debuts: debuts.append(entry)
                    group = groups.setdefault(heading,[])
                    if name not in group: group.append(name)
        if re.search('野外|地圖上遇見|團體戰|孵蛋|調查課題獎勵|首度登場|極巨對戰',heading):
            for line in lines:
                category = heading
                for part in line.splitlines():
                    part = part.strip()
                    if re.fullmatch('(?:一星|三星|五星|超級)團體戰',part):
                        category = part
                        continue
                    names = re.findall(r'「([^「」]{1,32})」(?=\*|、|與|等活動主題寶可夢)',part)
                    if re.fullmatch(r'[一-龥A-Z・]{1,32}\*',part.replace(' ','')):
                        names.append(part.rstrip('*'))
                    for name in names:
                        if re.search('團體戰|對戰|活動|研究|任務|道具|能量|獎勵',name): continue
                        items = groups.setdefault(category,[])
                        if name not in items: items.append(name)
        if re.search('獎勵加碼|限定招式|活動加成',heading):
            facts[heading] = [v for v in lines if len(v)<180 and re.search(r'倍|星星沙子|孵蛋|限定招式|階段|特殊招式|一般招式|入場券|上限|機率|璀璨|遠距|XP|時間延長',v)]
    names = list(dict.fromkeys(n for items in groups.values() for n in items))
    summary = '／'.join(f'{h}：{"、".join(items[:3])}' for h,items in list(groups.items())[:2]) or next((v for lines in facts.values() for v in lines), '活動內容待核實')
    result = dict(id=url.rsplit('/',1)[-1], source=url,title=p.title,windows=windows,
                  start=windows[0]['start'],end=windows[0]['end'],scheduleReview=changed_schedule or len(windows)>1,
                  kind='社群日' if '社群日' in p.title else '活動',sourceType='官方公告')
    for field,value in dict(debuts=debuts,summary=summary,pokemon=names,rosters=groups,bonuses=facts,cover=p.cover).items():
        if value: result[field]=value
    return result

if __name__=='__main__':
    links = read(INDEX).links
    if not 1<=len(links)<=80: raise ValueError('目錄格式異常')
    previous = json.loads(OUT.read_text()) if OUT.exists() else {}
    old = previous.get('records',[])
    records = {r['source']:r for r in old}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        verified = [r for r in pool.map(event,sorted(links)) if r]
    if not verified: raise ValueError('未確認任何活動，保留舊檔')
    for row in verified:
        prior = records.get(row['source'], {})
        if not prior and not row.get('start'): continue
        merged = dict(prior)
        if not prior.get('summary') and not prior.get('pokemon') or prior.get('parserVersion') == 2: merged['parserVersion'] = 2
        for key,value in row.items():
            if key in ('summary','pokemon') and prior.get(key) and prior.get('parserVersion') != 2: continue
            if key not in prior.get('lockedFields',[]): merged[key] = value
        records[row['source']] = merged
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    changed = list(records.values()) != old
    temp=OUT.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(checked=now,lastSuccessfulSync=now,modified=now if changed else previous.get('modified'),records=list(records.values())),ensure_ascii=False))
    temp.replace(OUT)
    print('官方目錄',len(links),'可確認時段',len(verified))
