"""링커리어 채용 공고(IT/개발 · 신입 · 인턴) 가운데 개발 직무만 받는다.

목록과 상세 모두 화면 HTML 의 __NEXT_DATA__ 에 들어 있는 데이터를 읽는다. 로그인하지 않는다.
다른 출처와 달리 해외 근무 공고를 빼지 않고 overseas 표시를 붙인다. 뺄지는 읽는 쪽에서 정한다.

    python3 -I linkareer.py --trial <일수> <출력 파일>   기존 이력과 대조만 한다(seen.json 등은 쓰지 않는다)
"""
import html
import json
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 로 돌면 스크립트 폴더가 경로에 없다
import origins  # noqa: E402

UA = "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
RECRUIT = 5  # 활동 종류: 채용
IT_DEV = 100003  # 대분류 「IT/개발」
JOB_TYPES = {"NEW": "신입", "INTERN": "인턴"}
DEV_CATEGORIES = {"백엔드/서버개발", "AI/ML엔지니어", "DevOps/클라우드/보안", "시스템/ERP개발"}
ANY_CATEGORY = "전체"  # 세부 직무를 고르지 않은 공고. 제목으로 가른다
MAX_CATEGORIES = 6  # 직무를 이보다 많이 단 것은 여러 직무를 묶은 모집이다
DEV_TITLE = re.compile(r"개발|엔지니어|프로그래머|백엔드|서버|보안|클라우드|데이터|Engineer|Developer|Backend|Back-end|Software|DevOps|SRE", re.I)
OFF_TITLE = re.compile(r"마케|기획|디자이너|영업|세일즈|알바|아르바이트|로컬라이제이션|Product Manager|Program Manager|사업개발", re.I)
TITLE_CAREER = re.compile(r"(\d+)\s*[-~]\s*(\d+)\s*년")
OVERSEAS_TITLE = re.compile(r"\[(미국|일본|중국|베트남|싱가포르)\]|\((Japan|USA?|Singapore|Vietnam)\)")  # 지역을 서울로 적고 제목에만 나라를 쓴 공고가 있다
MAX_CAREER_MIN = 1
MAX_PAGES = 40
FIRST_LOOKBACK = timedelta(days=7)  # 이 출처를 처음 도는 날은 일주일 치를 받는다
PHONE = re.compile(r"01[016789][-. ]?\d{3,4}[-. ]?\d{4}")  # 대행사 담당자 개인 번호. 공개 레포까지 가므로 지운다


def state(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as res:
        page = res.read().decode("utf-8", "replace")
    data = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not data:
        raise ValueError("화면에 공고 데이터가 없다")
    return json.loads(data.group(1))["props"]["pageProps"]["__APOLLO_STATE__"]


def listing(job_type, page):
    query = urllib.parse.urlencode({
        "filterBy_activityTypeID": RECRUIT, "filterBy_categoryIDs": IT_DEV, "filterBy_jobTypes": job_type,
        "filterBy_status": "OPEN", "orderBy_direction": "DESC", "orderBy_field": "CREATED_AT", "page": page})
    st = state(f"https://linkareer.com/list/recruit?{query}")
    found = []
    for key, a in st.items():
        if key.startswith("Activity:"):
            names = [st[c["__ref"]]["name"] for c in a.get("categories") or [] if c["__ref"] in st]
            found.append({**a, "categories": names})
    return found


def is_dev(post):
    names = set(post["categories"])
    if len(names) > MAX_CATEGORIES or OFF_TITLE.search(post["title"]):
        return False
    return bool(names & DEV_CATEGORIES) or (ANY_CATEGORY in names and bool(DEV_TITLE.search(post["title"])))


def text_of(markup):
    text = re.sub(r"<br[^>]*>|</(p|div|li|h\d|tr)>", "\n", markup or "")
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    return PHONE.sub("(전화번호 생략)", re.sub(r"\n\s*\n+", "\n\n", text).strip())


def day(ms):
    return datetime.fromtimestamp(ms / 1000).date().isoformat() if ms else None


def detail(pid):
    st = state(f"https://linkareer.com/activity/{pid}")
    a = st[f"Activity:{pid}"]
    markup = (st.get((a.get("detailText") or {}).get("__ref")) or {}).get("text") or ""
    a["text"], a["images"] = text_of(markup), re.findall(r'<img[^>]+src="(https?://[^"]+)"', markup)
    return a


def is_open(pid):
    """지워진 공고는 화면이 열려도 공고 데이터가 없다."""
    return (state(f"https://linkareer.com/activity/{pid}").get(f"Activity:{pid}") or {}).get("status") == "OPEN"


def career_of(title, job_types):
    if m := TITLE_CAREER.search(title):
        return [int(m.group(1)), int(m.group(2))]
    return [0, 100 if "EXPERIENCED" in job_types else 0]


def linkareer(since, seen):
    found = {}
    if not any(k.startswith("linkareer:") for k in seen):
        since = min(since, datetime.now() - FIRST_LOOKBACK)
    for job_type in JOB_TYPES:
        for page in range(1, MAX_PAGES + 1):
            posts, reached = listing(job_type, page), False
            for post in filter(is_dev, posts):
                key, url = f"linkareer:{post['id']}", f"https://linkareer.com/activity/{post['id']}"
                if key in seen or key in found:
                    continue
                time.sleep(random.uniform(1.0, 2.5))
                try:
                    a = detail(post["id"])
                except Exception as error:  # 한 건 때문에 이 출처를 통째로 잃지 않게, 목록에 있는 것만으로 남긴다
                    a = {**post, "text": f"(본문을 못 가져옴: {error})"}
                if a.get("createdAt") and datetime.fromtimestamp(a["createdAt"] / 1000) < since:
                    seen[key] = "old"
                    reached = True  # 올린 순서로 정렬돼 있어 이 뒤는 전부 더 오래됐다
                    break
                career = career_of(a["title"], a["jobTypes"])
                if career[0] > MAX_CAREER_MIN:
                    continue
                regions = [r["name"] for r in a.get("regions") or []]
                apply_to = a.get("applyDetail") or ""
                found[key] = {
                    "key": key, "site": "링커리어", "id": post["id"],
                    "company": a["organizationName"], "title": a["title"], "career": career,
                    "divisions": [JOB_TYPES[t] for t in a["jobTypes"] if t in JOB_TYPES],
                    "end": day(a.get("recruitCloseAt")) or "상시", "posted": day(a.get("createdAt")) or datetime.now().date().isoformat(),
                    "regions": regions, "categories": post["categories"], "overseas": "해외" in regions or bool(OVERSEAS_TITLE.search(a["title"])),
                    "origin": origins.normalize(apply_to if apply_to.startswith("http") else url),
                    "body": a["text"][:3000], "url": url,
                }
            if reached or len(posts) < 20:
                break
            time.sleep(random.uniform(1.0, 2.0))
    return list(found.values())


def trial(days, out):
    import collect
    seen = json.loads(collect.SEEN.read_text())
    titles = set(seen.get("_titles", []))
    posts, known = origins.postings(), set()
    for url, origin in origins.load().items():
        known |= origins.keys(origin, (posts.get(url) or {}).get("company_key", ""))
    items = linkareer(datetime.now() - timedelta(days=days), seen)
    for item in items:
        item["company_key"] = collect.company_key(item["company"])
        item["dup"] = ("원래 주소" if origins.keys(item["origin"], item["company_key"]) & known
                       else "회사 · 제목" if collect.same_posting(item) in titles else None)
    Path(out).write_text(json.dumps(items, ensure_ascii=False, indent=1))
    print(f"받음 {len(items)} · 새 공고 {sum(not i['dup'] for i in items)}")


if __name__ == "__main__" and "--trial" in sys.argv:
    trial(int(sys.argv[2]), sys.argv[3])
