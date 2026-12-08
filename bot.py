import json, os, re, time, html
import feedparser, requests
from deep_translator import GoogleTranslator, MyMemoryTranslator

try:  # yerli test üçün .env faylını oxuyur (GitHub-da lazım deyil)
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ----------------- AYARLAR -----------------
DRY = os.environ.get("DRY_RUN") == "1"  # 1 olarsa: Telegrama göndərmir, yalnız ekrana yazır
TOKEN = os.environ.get("BOT_TOKEN")
CHANNEL = os.environ.get("CHANNEL")
if not DRY and not (TOKEN and CHANNEL):
    raise SystemExit("BOT_TOKEN və CHANNEL təyin edilməyib (test üçün DRY_RUN=1 işlədin)")

SEEN_FILE = "seen.json"
MAX_PER_RUN = 15  # bir işə düşəndə maksimum neçə xəbər göndərilsin
UA = {"User-Agent": "Mozilla/5.0 (compatible; XeberciBot/1.0)"}

# kind="az"    -> Azərbaycan dilindəki lent, AZ açar sözləri ilə süzülür
# kind="azw"   -> Azərbaycan dilindəki DÜNYA xəbərləri lenti, AZ dünya açar sözləri ilə süzülür
# kind="world" -> xarici lent, dünya açar sözləri ilə süzülür və Azərbaycan dilinə tərcümə olunur
FEEDS = [
    # --- Azərbaycan ---
    {"name": "Oxu.az", "url": "https://oxu.az/feed", "kind": "az"},
    {"name": "Trend", "url": "https://az.trend.az/feeds/index.rss", "kind": "az"},  # yoxlanmalıdır
    {"name": "APA", "url": "https://apa.az/rss", "kind": "az"},          # yoxlanmalıdır
    # --- Ölkədən kənar mənbələr (GitHub-da işləyir, Azərbaycandan bloklana bilər) ---
    # Azadlıq Radiosu: ünvanlar saytın rəsmi RSS səhifəsindən (azadliq.org/rssfeeds) götürülüb
    {"name": "Azadlıq Radiosu", "url": "https://www.azadliq.org/api/z_-jql-vomx-tpevyrqi", "kind": "az"},   # Azərbaycan xəbərləri
    {"name": "Azadlıq Radiosu", "url": "https://www.azadliq.org/api/zmukrl-vomx-tpeyi-q", "kind": "az"},     # İnsan haqları
    {"name": "Azadlıq Radiosu", "url": "https://www.azadliq.org/api/z_ubmpl-vomx-tpevio__", "kind": "az"},   # Məhkəmə
    {"name": "Azadlıq Radiosu", "url": "https://www.azadliq.org/api/z_bjtl-vomx-tpevvrqq", "kind": "azw"},   # Dünya xəbərləri
    # Aşağıdakı iki ünvan yoxlanmalıdır (testdə [BOŞ] və ya [XƏTA] çıxsa, silin):
    {"name": "Day.az", "url": "https://news.day.az/rss/", "kind": "az"},
    {"name": "Meydan TV", "url": "https://www.meydan.tv/feed/", "kind": "az"},
    # RSS linkini tapıb # işarəsini silin:
    # {"name": "Report", "url": "RSS_LINKI", "kind": "az"},
    # {"name": "Qafqazinfo", "url": "RSS_LINKI", "kind": "az"},
    # {"name": "AZƏRTAC", "url": "RSS_LINKI", "kind": "az"},
    # --- Dünya ---
    {"name": "BBC", "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml", "kind": "world"},
    {"name": "BBC World", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "kind": "world"},
    {"name": "Al Jazeera", "url": "https://www.aljazeera.com/xml/rss/all.xml", "kind": "world"},
    {"name": "DW", "url": "https://rss.dw.com/rdf/rss-en-world", "kind": "world"},
]

# Azərbaycan açar sözləri (kök şəklində; hərf fərqləri avtomatik nəzərə alınır)
AZ_KEYWORDS = [
    "qadağa", "qadağan", "cərimə", "həbs", "saxlanıl", "tutul",
    "məhkəm", "hökm", "azadlıqdan məhrum", "yeni qayda", "qadağ",
]

# Dünya açar sözləri (ingiliscə)
WORLD_KEYWORDS = [
    "iran", "tehran", "houthi", "ansar allah", "ansarullah",
    "yemen", "saudi", "red sea", "hormuz",
]

# Tərcümədən sonra düzəldilməli sözlər. Nümunə: {"səhv yazılış": "düzgün yazılış"}
LEXICON = {
    # "Hutilər": "Ənsarullah",
}
# Azərbaycan lentlərində bu bölmələrin xəbərləri atlanır (linkdə bu hissələr varsa)
SKIP_LINK_PARTS = ["/idman/", "/sport/", "/magazin/", "/shou-biznes/"]

# Azərbaycan saytlarının xarici xəbər bölmələri: linkdə bu hissələr varsa,
# xəbər aşağıdakı Azərbaycan dilində DÜNYA açar sözləri ilə süzülür (tərcümə lazım deyil)
WORLD_LINK_PARTS = ["/dunya/", "/europe/", "/asia/", "/america/", "/africa/", "/world/"]
AZ_WORLD_KEYWORDS = [
    "iran", "tehran", "husi", "huti", "ənsarullah", "yəmən",
    "səudiyyə", "hörmüz", "qırmızı dəniz",
]
# -------------------------------------------

TR = str.maketrans({"ə": "e", "ı": "i", "ö": "o", "ü": "u", "ç": "c", "ş": "s", "ğ": "g"})


def norm(s):
    s = s.replace("İ", "i").replace("I", "ı").lower()
    return s.translate(TR)


AZ_NORM = [norm(k) for k in AZ_KEYWORDS]
WORLD_RE = re.compile(r"\b(?:" + "|".join(re.escape(norm(k)) for k in WORLD_KEYWORDS) + ")")
AZ_WORLD_RE = re.compile(r"\b(?:" + "|".join(re.escape(norm(k)) for k in AZ_WORLD_KEYWORDS) + ")")


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()


def matches(kind, text, link=""):
    n = norm(text)
    if kind == "azw":  # Azərbaycan dilində dünya xəbərləri lenti (tərcümə lazım deyil)
        return bool(AZ_WORLD_RE.search(n))
    if kind == "az":
        if any(p in link for p in WORLD_LINK_PARTS):  # saytın xarici xəbər bölməsi
            return bool(AZ_WORLD_RE.search(n))
        return any(k in n for k in AZ_NORM)
    return bool(WORLD_RE.search(n))


def _google(text):
    return GoogleTranslator(source="auto", target="az").translate(text)


def _mymemory(text):
    return MyMemoryTranslator(source="en-US", target="az-AZ").translate(text)


FAILS = 0  # ardıcıl uğursuzluq sayı; 3-ə çatsa bu işdə tərcümədən vaz keçilir


def to_az(text):
    global FAILS
    if FAILS >= 3:
        return text, False
    out = None
    for fn in (_google, _mymemory):  # əvvəl Google, alınmasa ehtiyat xidmət
        for attempt in range(2):
            try:
                time.sleep(2)  # limitə düşməmək üçün fasilə
                res = fn(text)
                if res and "MYMEMORY WARNING" not in res.upper():
                    out = res
                    break
            except Exception as ex:
                print(f"Tərcümə xətası ({fn.__name__}, cəhd {attempt + 1}):", str(ex)[:70])
                time.sleep(3)
        if out:
            break
    if not out:
        FAILS += 1
        return text, False
    FAILS = 0
    for a, b in LEXICON.items():
        out = out.replace(a, b)
    return out, True


def fetch(url):
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    return feedparser.parse(r.content)


def send(text):
    if DRY:
        print("[TEST] " + text.replace("\n", " | "))
        return
    r = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHANNEL, "text": text, "parse_mode": "HTML"},
        timeout=20,
    )
    if not r.ok:
        print("Telegram xətası:", r.text)


first_run = (not os.path.exists(SEEN_FILE)) and not DRY
seen = set()
if os.path.exists(SEEN_FILE) and not DRY:
    seen = set(json.load(open(SEEN_FILE)))

sent = 0
for f in FEEDS:
    name, kind = f["name"], f["kind"]
    try:
        feed = fetch(f["url"])
    except Exception as ex:
        print(f"[XƏTA] {name}: {ex}")
        continue
    if not feed.entries:
        print(f"[BOŞ] {name}: lent boşdur və ya RSS deyil")
        continue

    if DRY and os.environ.get("SHOW") == "1":  # lentin ilk 3 başlığını göstərir
        for x in feed.entries[:3]:
            print(f"   ({name}) {clean(x.get('title', ''))[:90]}")

    matched = 0
    for e in reversed(feed.entries[:20]):  # köhnədən yeniyə
        link = e.get("link")
        if not link or link in seen:
            continue
        if kind == "az" and any(p in link for p in SKIP_LINK_PARTS):
            seen.add(link)
            continue
        title = clean(e.get("title", ""))
        text = title + " " + clean(e.get("summary", ""))[:500]

        if not matches(kind, text, link):
            seen.add(link)
            continue
        matched += 1
        if first_run:
            seen.add(link)
            continue
        if sent >= MAX_PER_RUN:
            continue  # seen-ə yazılmır, növbəti işdə göndəriləcək

        if kind == "world":
            title_az, ok = to_az(title)
            if not ok:
                print(f"[ATLANDI] tərcümə alınmadı, növbəti işdə yenidən cəhd olunacaq: {title[:60]}")
                continue  # seen-ə yazılmır
            msg = f"<b>{html.escape(title_az)}</b>\n🌐 avtomatik tərcümə\n\n📰 {html.escape(name)}\n{link}"
        else:
            msg = f"<b>{html.escape(title)}</b>\n\n📰 {html.escape(name)}\n{link}"

        send(msg)
        seen.add(link)
        sent += 1
        time.sleep(0 if DRY else 3)

    print(f"[OK] {name}: {len(feed.entries)} xəbər, {matched} uyğun gəldi")

if not DRY:
    json.dump(list(seen)[-3000:], open(SEEN_FILE, "w"))
print(f"Cəmi göndərilən (və ya test edilən): {sent}")
