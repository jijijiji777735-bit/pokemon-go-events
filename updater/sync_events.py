"""讀官方繁中目錄。僅匯入本文明列台灣活動時段的公告。"""
import concurrent.futures
import datetime as dt
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.request import urlopen
from urllib.error import HTTPError
import time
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
    for attempt in range(4):
        try:
            return read_once(url)
        except HTTPError as error:
            if error.code not in (429, 502, 503, 504) or attempt == 3:
                raise
            delay = error.headers.get('Retry-After', '')
            if delay.isdigit() and int(delay) > 30:
                raise
            time.sleep(max(2 ** (attempt + 1), int(delay) if delay.isdigit() else 0))

def read_once(url):
    with urlopen(url, timeout=25) as res:
        if urlsplit(res.url).hostname not in ('pokemongo.com','www.pokemongo.com') or res.headers.get_content_type() != 'text/html':
            raise ValueError('來源異常')
        raw = res.read(4000001)
        if len(raw)>4000000:
            raise ValueError('公告過大')
    page = Page()
    page.feed(raw.decode('utf-8'))
    return page

DATE = r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:[（(][週星期一二三四五六日天]+[）)])?'
TIME = r'(\d{1,2})[:：](\d{2})'
PERIOD = re.compile(DATE + TIME + r'(?:～|~|至|到|－|—)(?:' + DATE + r')?' + TIME)
ZONE = dt.timezone(dt.timedelta(hours=8))

def parse_periods(page):
    windows, deadlines = [], []
    for heading, lines in page.sections.items():
        for line in lines:
            if not re.search('台灣時間|臺灣時間', line):
                continue
            compact = re.sub(r'\s+', '', line)
            for match in PERIOD.finditer(compact):
                y,m,d,h,i,y2,m2,d2,h2,i2 = match.groups()
                if not y:
                    continue
                end_year = int(y2 or y)
                if m2 and not y2 and int(m2) < int(m):
                    end_year += 1
                try:
                    start = dt.datetime(*map(int,(y,m,d,h,i)),tzinfo=ZONE)
                    end = dt.datetime(*map(int,(end_year,m2 or m,d2 or d,h2,i2)),tzinfo=ZONE)
                except ValueError:
                    continue
                if end <= start:
                    continue
                window = dict(start=start.isoformat(),end=end.isoformat())
                if re.search('領獎|領取|點數|加成|加碼|限定招式|進化期限', heading + line):
                    window['heading'] = heading or '其他適用時段'
                    target = deadlines
                else:
                    target = windows
                if window not in target:
                    target.append(window)
    return sorted(windows,key=lambda w:w['start']), deadlines

def event(url):
    p = read(url)
    if not p.title:
        return None
    notice = re.compile(r'(?:活動|對戰日|社群日|團體戰日).{0,12}(?:取消|延期|延後舉行)|(?:取消|延期舉行).{0,6}(?:活動|對戰日|社群日)')
    evidence = [s for s in [p.title, *p.paragraphs] if notice.search(s)]
    if any(w in p.title for w in ('取消','延期','延後舉行')) and p.title not in evidence:
        evidence.insert(0,p.title)
    changed_schedule = bool(evidence)
    change = {}
    if evidence:
        # 未確認影響地區時，保留原時間與證據，交由人工判讀。
        status = '待核實異動範圍'
        # 僅接受獨立、肯定陳述；排除假設句、局部地區及其他活動。
        for sentence in evidence:
            match = re.fullmatch(r'(?:本活動|此次活動)(?:在|於)?(全球|台灣|臺灣)(?:地區)?(?:場次)?(?:已|將)?(取消|延期|延後舉行)[。！!]?', sentence.strip())
            if match:
                status = '取消' if match[2] == '取消' else '延期'
                change['scheduleScope'] = '全球' if match[1] == '全球' else '台灣'
                break
        change['scheduleNotice'] = dict(status=status,evidence=evidence,source=url)
    windows, deadlines = parse_periods(p)
    if not windows:
        return dict(source=url,title=p.title,scheduleReview=True,**change) if evidence else None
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
    result.update(change)
    if deadlines: result['deadlineWindows'] = deadlines
    for field,value in dict(debuts=debuts,summary=summary,pokemon=names,rosters=groups,bonuses=facts,cover=p.cover).items():
        if value: result[field]=value
    return result

if __name__=='__main__':
    links = read(INDEX).links
    if not 1<=len(links)<=80: raise ValueError('目錄格式異常')
    previous = json.loads(OUT.read_text()) if OUT.exists() else {}
    old = previous.get('records',[])
    records = {r['source']:r for r in old}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        verified = [r for r in pool.map(event,sorted(links)) if r]
    if not verified: raise ValueError('未確認任何活動，保留舊檔')
    notices = {item['source']:item for item in previous.get('pendingScheduleNotices',[])}
    for row in verified:
        prior = records.get(row['source'], {})
        if row.get('scheduleNotice'):
            notices[row['source']] = row['scheduleNotice']
        if not prior and not row.get('start'): continue
        merged = dict(prior)
        if not prior.get('summary') and not prior.get('pokemon') or prior.get('parserVersion') == 2: merged['parserVersion'] = 2
        for key,value in row.items():
            if key in ('summary','pokemon') and prior.get(key) and prior.get('parserVersion') != 2: continue
            if key not in prior.get('lockedFields',[]): merged[key] = value
        records[row['source']] = merged
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    changed = list(records.values()) != old or list(notices.values()) != previous.get('pendingScheduleNotices',[])
    temp=OUT.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(pendingScheduleNotices=list(notices.values()),checked=now,lastSuccessfulSync=now,modified=now if changed else previous.get('modified'),records=list(records.values())),ensure_ascii=False))
    temp.replace(OUT)
    print('官方目錄',len(links),'可確認時段',len(verified))
