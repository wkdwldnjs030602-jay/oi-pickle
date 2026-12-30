"""오이피클: 오이(OI) 식단, 영양제 기록 미니앱 백엔드.

PROJECT_REF의 오이 서버와 통신하고, 새 버전이 있는지만 공개 저장소에서 확인한다(사용자 정보는 보내지 않음). 연결 토큰은 DATA_DIR에 피클 사용자별로 저장하며
화면, 응답, 로그에 내보내지 않는다.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from flask import Flask, g, jsonify, request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(HERE), ".oi-pickle-data")
KST = timezone(timedelta(hours=9))
VERSION = "1.2.3"
MIN_SERVER = "1.2.2"  # 이 화면이 필요로 하는 서버 버전
REPO = "wkdwldnjs030602-jay/oi-pickle"
PROJECT_REF = "wihszyveukxkjoyamhwm"  # 비밀값이 아님
GUIDE = """# 오이피클 사용 지침 (피클용)

- 기능은 `mini-app call`로 부른다. 정확한 옵션은 `mini-app --help`를 따른다.
- 연결 코드, 동의, 처음 정보, 영양제 라벨 확인, 함께 보기 설정, 모두 지우기는 **사용자가 화면에서 직접** 한다. 대신 누르거나 채팅으로 코드를 받지 않는다.
- 데이터 폴더와 연결 토큰을 열거나 출력하지 않는다.
- 진단, 복용량 변경, 치료 조언을 하지 않는다. 증상이 있으면 다니는 병원에 연락하라고 안내한다.
- ok가 true일 때만 저장했다고 말한다. 아니면 message를 그대로 알린다.
- 사용자에게는 **짧고 쉬운 말로** 답한다. 기록 ID, HTTP 코드, version, 영어 항목 이름, JSON은 사용자가 물을 때만 보여 준다. 예: "점심에 두부 150g과 나물(양 모름)을 기록했어요."

| 할 일 | 호출 |
|---|---|
| 오늘 안내 | GET api/brief. text를 그대로 전하고 조언을 덧붙이지 않는다 |
| 오늘 자세히 | GET api/day 또는 api/day?date=YYYY-MM-DD |
| "이거 먹어도 돼?" | GET api/cautions?q=음식. 결과와 source만 근거로 답한다. 결과가 없으면 "안전하다는 뜻은 아니다"라고 알린다 |
| 배우자의 오늘 | GET api/partner. 응답에 있는 것만 전한다. 없는 항목은 "공유하지 않은 항목"이라고만 하고 이유를 짐작하지 않는다 |
| 음식 자료 찾기 | GET api/foods?q=음식 |
| 기록 | POST api/record {"kind":"meal, supplement, activity, weight 중 하나","data":{...}} |
| 등록한 영양제 | GET api/products |
| 영양제 등록 | POST api/product |

## 업데이트 ("오이피클 업데이트해 줘")
1. 새로 만들지 않는다. 지금 있는 오이피클을 `mini-app update`로 바꾼다.
2. https://github.com/wkdwldnjs030602-jay/oi-pickle 의 app.py와 index.html을 받아 **두 파일만** 통째로 바꾼다. 내용은 고치지 않는다.
3. 데이터 폴더와 연결은 지우지 않는다.
4. 끝나면 GET api/load의 version을 확인하고 api/guide를 다시 읽는다.
5. "⋯ 메뉴에서 이 미니앱 신뢰하기를 한 번 더 눌러 주세요"라고 알려 준다. 신뢰하기를 대신 누르지 않는다.

## 두 사람 기록
- api/record는 **지금 피클을 쓰는 본인** 기록이다. "아내가 먹었어"처럼 다른 사람 이야기는 저장하지 않고, 그 사람이 자기 피클에서 기록해야 한다고 알린다.
- 배우자 기록은 볼 수만 있고 고치거나 지울 수 없다.

## 식사
{"kind":"meal","data":{"external_id":"chat-20260101-lunch-1","local_date":"YYYY-MM-DD","meal_type":"lunch","status":"consumed","items":[{"name":"두부","amount":150,"unit":"g","basis":"user_reported","food_code":"찾은 코드"},{"name":"나물","amount":null,"unit":null,"basis":"unknown"}]}}
- meal_type: breakfast, lunch, dinner, snack. status: consumed, planned.
- basis: user_reported(사용자가 말함), photo_estimate(사진 추정), label(라벨), unknown(모름).
- 모르는 분량은 amount와 unit을 null로 둔다. **성분 수치를 짐작해서 넣지 않는다.** 음식 자료에 **같은 음식**이 있으면 food_code를(unit은 자료의 base_unit 또는 serving_unit만), 포장 라벨을 읽었으면 "nutrients":{"kcal":120},"nutrient_basis":"label"을 넣는다.
- 쓸 수 있는 성분: kcal, protein_g, folate_dfe_ug, iron_mg, calcium_mg, vitd_ug, omega3_mg, fiber_g, choline_mg, caffeine_mg.
- 자료를 찾으면 첫 번째 결과를 쓰되 maker가 있는 것은 사용자가 그 업체를 말했을 때만 쓴다. 같은 음식이 없으면 비슷한 것으로 바꾸지 않고 이름만 기록한다. 예: 두부를 두부전으로 바꾸지 않는다.
- "바나나, 생것"처럼 쉼표가 있는 이름은 재료 자료다. 종류를 말하지 않으면 가장 앞의 것을 쓴다. 고기와 생선은 조리한 것으로 고른다.
- 재료 자료는 보통 g으로 적는다. 사용자가 "사과 1개"처럼 말했는데 자료의 serving_unit이 "개"가 아니면 무게를 짐작하지 않고, 몇 g쯤인지 또는 1인분(100g)으로 할지 묻는다.
- 사진으로 기록할 때는 음식 이름과 분량을 사용자에게 먼저 확인한다.
- 응답의 alerts가 있으면 advice를 짧게 전한다. 놀라게 하지 않는다.

## 영양제 등록 (사진, 판매 페이지, 검색)
{"name":"제품 이름","maker":"제조사 또는 null","unit":"정","source":"photo 또는 web","source_url":"https 주소 또는 null","nutrients":{"folate":400,"folate_unit":"ug","iron_mg":14,"vitd_ug":25}}
- nutrients는 **1정(1포, 1캡슐)에 든 양**이다. 라벨이 하루 2정 기준이면 2로 나눈다. 비타민D는 40 IU가 1µg이다.
- 쓸 수 있는 성분: folate, iron_mg, calcium_mg, vitd_ug, omega3_mg, choline_mg, fiber_g, protein_g, vita_rae_ug, iodine_ug.
- omega3_mg는 **EPA와 DHA를 더한 양**이다. "정제어유 1,000mg" 같은 기름 전체의 양을 넣지 않는다. EPA와 DHA 양이 없으면 빼고 알린다.
- folate_unit: 라벨에 DFE라고 적혀 있으면 "ug_dfe", 아니면 "ug".
- 라벨이나 페이지에서 직접 읽은 값만 넣는다. 못 찾은 성분은 빼고, 찾지 못했다고 말한다.
- 등록 뒤 "오이피클 영양제 화면에서 라벨과 같은지 확인해 주세요"라고 안내한다. 확인 전에는 기록할 수 없다.

## 영양제 기록
{"kind":"supplement","data":{"external_id":"chat-20260101-pre-1","local_date":"YYYY-MM-DD","product_id":"등록한 제품 id","slot":"아침","quantity":1,"status":"taken"}}

## 움직임, 몸무게
{"kind":"activity","data":{"external_id":"...","local_date":"YYYY-MM-DD","name":"걷기","minutes":30}}
{"kind":"weight","data":{"external_id":"...","local_date":"YYYY-MM-DD","kg":59.2}}

- 다시 보낼 때는 같은 external_id와 같은 내용을 쓴다.
- 409 possible_duplicate는 저장되지 않은 상태다. 사용자에게 묻고, 별도 기록이 맞으면 data에 "confirm_duplicate":true를 넣어 다시 보낸다.
"""
os.umask(0o077)
app = Flask(__name__, root_path=HERE)


class Stop(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def server():
    if os.environ.get("OI_LOCAL", "").startswith("http://127.0.0.1:"):
        return os.environ["OI_LOCAL"]
    if not re.fullmatch(r"[a-z0-9]{20}", PROJECT_REF):
        raise Stop(500, "config_missing", "app.py의 PROJECT_REF를 확인해 주세요.")
    return "https://" + PROJECT_REF + ".supabase.co/functions/v1/oi/v1"


def db():
    if "db" not in g:
        os.makedirs(DATA_DIR, exist_ok=True)
        g.db = sqlite3.connect(os.path.join(DATA_DIR, "oi.db"), timeout=5)
        g.db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    return g.db


@app.teardown_appcontext
def close_db(_e):
    c = g.pop("db", None)
    if c is not None:
        c.close()


def key(k):
    uid = request.headers.get("X-User", "").strip()
    if not uid:
        raise Stop(401, "no_pickle_user", "피클 사용자 정보를 받지 못했어요.")
    return hashlib.sha256(uid.encode()).hexdigest()[:32] + ":" + k


def get(k):
    row = db().execute("SELECT v FROM kv WHERE k = ?", (key(k),)).fetchone()
    return json.loads(row[0]) if row else None


def put(k, v):
    db().execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (key(k), json.dumps(v, ensure_ascii=False)))
    db().commit()


def drop(k):
    db().execute("DELETE FROM kv WHERE k = ?", (key(k),))
    db().commit()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):  # 토큰이 다른 주소로 넘어가지 않게 한다
        return None


def call(method, path, data=None, headers=None, token=None):
    """우리 서버 호출. (HTTP 코드, JSON). 연결 실패는 (0, {})."""
    h = {"Content-Type": "application/json", "User-Agent": "oi-pickle/" + VERSION, **(headers or {})}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(server() + path, method=method, headers=h,
                                 data=None if data is None else json.dumps(data).encode())
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as r:
            status, raw = r.status, r.read(1500000)
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read(150000)
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, {}
    try:
        out = json.loads(raw)
    except ValueError:
        out = {}
    return status, out if isinstance(out, dict) else {}


def authed(method, path, data=None, headers=None):
    t = get("token")
    if not t:
        raise Stop(409, "not_connected", "먼저 연결 코드를 입력해 주세요.")
    status, out = call(method, path, data, headers, t["token"])
    if status == 0:
        raise Stop(502, "server_unreachable", "서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    if status == 401:
        drop("token")
        raise Stop(409, "not_connected", "연결이 끝났어요. 새 연결 코드가 필요해요.")
    return status, out


def body():
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


@app.before_request
def json_only():
    if request.method == "POST" and not (request.content_type or "").startswith("application/json"):
        raise Stop(415, "json_only", "JSON으로 보내 주세요.")


@app.errorhandler(Stop)
def on_stop(e):
    return jsonify(ok=False, code=e.code, message=e.message), e.status


@app.errorhandler(Exception)
def on_error(e):
    status = getattr(e, "code", 500)
    status = status if isinstance(status, int) else 500
    return jsonify(ok=False, code="miniapp_error", message="미니앱 오류: " + type(e).__name__), status


def reply(status, out):
    good = status in (200, 201)
    return jsonify({**out, "ok": good, "http": status}), 200 if good else status


def query(name):
    v = request.args.get(name)
    return "" if v is None else "?" + urllib.parse.urlencode({name: v[:50]})


def path_id(v):
    if not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", v):
        raise Stop(422, "invalid_input", "id를 확인해 주세요.")
    return v


@app.after_request
def no_store(res):
    res.headers["Cache-Control"] = "no-store"
    return res


@app.get("/api/load")
def load():
    """앱을 열 때 피클이 사용자 정보 없이 미리 부른다. 개인 상태를 넣지 않는다."""
    return jsonify(ok=True, version=VERSION)


@app.get("/api/state")
def state():
    if not get("token"):
        return jsonify(ok=True, version=VERSION, connected=False)
    status, out = authed("GET", "/me")
    return reply(status, {**out, "version": VERSION, "connected": True})


@app.post("/api/connect")
def connect():
    code = re.sub(r"\s", "", str(body().get("code", "")))
    if not re.fullmatch(r"\d{6}", code):
        raise Stop(422, "invalid_code", "연결 코드 6자리를 입력해 주세요.")
    put("check", 1)  # 사용자 정보와 저장 폴더를 먼저 확인해 코드가 헛되이 쓰이지 않게 한다
    status, out = call("POST", "/pair", {"code": code})
    if status == 0:
        raise Stop(502, "server_unreachable", "서버에 연결하지 못했어요.")
    if status != 201 or not out.get("token"):
        raise Stop(status if status >= 400 else 502, out.get("code", "pair_failed"), out.get("message", "연결하지 못했어요."))
    old = get("token")
    put("token", {"token": out["token"], "at": datetime.now(KST).isoformat(timespec="seconds")})
    if old:
        call("POST", "/unpair", token=old["token"])
    return jsonify(ok=True)


@app.post("/api/disconnect")
def disconnect():
    t = get("token")
    if t:
        status, _ = call("POST", "/unpair", token=t["token"])
        if status not in (200, 401):
            raise Stop(502, "server_unreachable", "서버의 연결을 끊지 못했어요. 다시 시도해 주세요.")
        drop("token")
    return jsonify(ok=True)


@app.post("/api/consent")
def consent():
    return reply(*authed("POST", "/consent", body()))


@app.post("/api/profile")
def profile():
    return reply(*authed("PUT", "/profile", body()))


@app.post("/api/erase")
def erase():
    status, out = authed("DELETE", "/me", body())
    if status == 200:
        drop("token")
    return reply(status, out)


@app.get("/api/day")
def day():
    return reply(*authed("GET", "/day" + query("date")))


@app.get("/api/brief")
def brief():
    return reply(*authed("GET", "/brief" + query("date")))


_release = {"at": 0.0, "data": None}


@app.get("/api/update")
def update_check():
    """공개 저장소의 버전만 읽는다. 코드를 받아 실행하지 않는다."""
    if time.time() - _release["at"] > 600:
        _release["at"] = time.time()
        url = os.environ.get("OI_LOCAL_RELEASE", "")
        if not url.startswith("http://127.0.0.1:"):
            url = "https://raw.githubusercontent.com/" + REPO + "/main/app.py"
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                text = r.read(8000).decode("utf-8", "ignore")
            found = [re.search(r'^%s = "(\d+(?:\.\d+){2})"' % k, text, re.M) for k in ("VERSION", "MIN_SERVER")]
            _release["data"] = {"latest": found[0][1], "min_server": found[1][1] if found[1] else "0.0.0"} if found[0] else None
        except (OSError, ValueError):
            _release["data"] = None
    d = _release["data"]
    newer = bool(d) and tuple(map(int, d["latest"].split("."))) > tuple(map(int, VERSION.split(".")))
    return jsonify(ok=True, checked=bool(d), current=VERSION, newer=newer, **(d or {}))


@app.get("/api/partner")
def partner():
    return reply(*authed("GET", "/partner" + query("date")))


@app.post("/api/share")
def share():
    return reply(*authed("PUT", "/share", body()))


@app.get("/api/foods")
def foods():
    return reply(*authed("GET", "/foods" + query("q")))


@app.get("/api/cautions")
def cautions():
    return reply(*authed("GET", "/cautions" + query("q")))


@app.get("/api/products")
def products():
    return reply(*authed("GET", "/products"))


@app.post("/api/product")
def product():
    return reply(*authed("POST", "/products", body()))


@app.post("/api/product_confirm")
def product_confirm():
    b = body()
    return reply(*authed("PUT", "/products/" + path_id(b.pop("id", None)), b))


@app.post("/api/product_remove")
def product_remove():
    return reply(*authed("DELETE", "/products/" + path_id(body().get("id"))))


@app.post("/api/record")
def record():
    b = body()
    path = {"meal": "/meals", "supplement": "/supplements", "activity": "/activities", "weight": "/weights"}.get(b.get("kind"))
    data = b.get("data")
    if not path or not isinstance(data, dict):
        raise Stop(422, "invalid_input", "kind와 data를 확인해 주세요.")
    ext = data.get("external_id")
    if not isinstance(ext, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", ext):
        raise Stop(422, "invalid_input", "data.external_id는 영문, 숫자, . _ - 로 80자 이내여야 합니다.")
    return reply(*authed("POST", path, data, {"Idempotency-Key": ext}))


@app.post("/api/edit")
def edit():
    b = body()
    if not isinstance(b.get("changes"), dict):
        raise Stop(422, "invalid_input", "changes를 확인해 주세요.")
    return reply(*authed("PATCH", "/entries/" + path_id(b.get("id")), b["changes"], {"If-Match": str(b.get("version", ""))}))


@app.post("/api/remove")
def remove():
    b = body()
    return reply(*authed("DELETE", "/entries/" + path_id(b.get("id")), headers={"If-Match": str(b.get("version", ""))}))


@app.get("/api/guide")
def guide():
    return jsonify(ok=True, version=VERSION, guide=GUIDE)
