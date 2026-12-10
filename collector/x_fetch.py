"""Đọc bài X qua Nitter (bản đọc X công khai có RSS), không cần tài khoản.

Nguồn X lưu trong database ở một trong các dạng:
  list:<id>   List X (x.com/i/lists/<id>)  -> đọc cả List một lần, ít bị chặn nhất
  @tên        một tài khoản               -> Nitter hay chặn khi đọc nhiều tài khoản lẻ (lỗi 429)
  https://... link RSS có sẵn (rss.app...)
"""
import hashlib
import json
import os
import re

import web_fetch

# Các máy Nitter công khai, thử lần lượt (máy lấy được gần nhất thử trước). Máy cộng đồng có thể ngừng bất cứ lúc
# nào: trạng thái từng máy hiện ở trang Cài đặt nguồn; thêm hoặc bớt máy ở danh sách này.
NITTER_HOSTS = ["nitter.kareem.one", "nitter.tiekoetter.com", "xcancel.com", "nitter.poast.org",
                "nitter.privacyredirect.com", "nitter.net", "nitter.space", "lightbrd.com",
                "nuku.trabun.org", "nitter.catsarch.com"]
RT = re.compile(r"^RT by @(\w+):\s*")


def feed_path(value):
    v = value.strip()
    if v.startswith("list:"):
        return f"i/lists/{v[5:]}"
    if v.startswith("@"):
        return v[1:]
    return None


def _tidy(m):
    """Link về x.com, bài chia sẻ lại ghi cho người chia sẻ, mã tin cố định theo link X."""
    link = re.sub(r"^https?://[^/]+", "https://x.com", m["link"] or "").split("#")[0]
    title = m["text"].split(". ", 1)[0] if m.get("text") else ""
    who = (m.get("sender") or "").lstrip("@")
    rt = RT.match(m.get("raw_title") or title)
    if rt:
        who = rt.group(1)
    m["text"] = RT.sub("", m.get("raw_title") or m["text"]).strip() or m["text"]
    m["link"] = link
    m["urls"] = []
    m["uid"] = "x-" + hashlib.md5(link.encode()).hexdigest()[:12]
    m["group"] = "X · @" + who if who else "X"
    m["source"] = "x"
    return m


def host_order(health):
    """Máy lấy được gần nhất lên đầu; máy chưa từng lấy được giữ thứ tự gốc."""
    return sorted(NITTER_HOSTS, key=lambda h: health.last_ok("svc:nitter:" + h) if health else "", reverse=True)


_BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
           "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")  # mã công khai của web x.com, không phải bí mật
_LIST_URL = "https://x.com/i/api/graphql/HjsWc-nwwHKYwHenbHm-tw/ListLatestTweetsTimeline"
_FEATURES = {k: True for k in (
    "creator_subscriptions_tweet_preview_api_enabled", "c9s_tweet_anatomy_moderator_badge_enabled",
    "tweetypie_unmention_optimization_enabled", "responsive_web_edit_tweet_api_enabled",
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled", "view_counts_everywhere_api_enabled",
    "longform_notetweets_consumption_enabled", "responsive_web_twitter_article_tweet_consumption_enabled",
    "longform_notetweets_rich_text_read_enabled", "longform_notetweets_inline_media_enabled",
    "rweb_video_timestamps_enabled", "responsive_web_graphql_exclude_directive_enabled",
    "freedom_of_speech_not_reach_fetch_enabled", "standardized_nudges_misinfo",
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled",
    "responsive_web_graphql_timeline_navigation_enabled")}
_FEATURES.update({k: False for k in (
    "tweet_awards_web_tipping_enabled", "verified_phone_label_enabled",
    "responsive_web_media_download_video_enabled",
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled", "responsive_web_enhance_cards_enabled")})


def mask(msg):
    """Che cookie trong thông báo lỗi trước khi ghi log, cắt ngắn."""
    for k, name in (("X_AUTH_TOKEN", "auth_token"), ("X_CT0", "ct0")):
        if os.environ.get(k):
            for v in (os.environ[k], _env(k, name)):
                if len(v) > 3:
                    msg = msg.replace(v, "***")
    return " ".join(msg.split())[:220]


def _env(k, name):
    """Lấy cookie từ secret, bỏ khoảng trắng/ngoặc/tiền tố "ct0=" nếu lỡ dán kèm."""
    v = os.environ[k].strip().strip('"\'').strip()
    m = re.search(rf"(?:^|[;\s]){name}=([^;\s]+)", v)  # lỡ dán cả chuỗi cookie: lấy đúng phần name=
    return m.group(1) if m else v


def _shape(v):
    """Mô tả hình dạng cookie (độ dài, có phải hex) để chẩn đoán, không lộ giá trị."""
    return f"{len(v)} ký tự, {'hex' if re.fullmatch(r'[0-9a-f]+', v) else 'không phải hex'}"


def _get(variables):
    import urllib.parse
    import urllib.request
    q = urllib.parse.urlencode({"variables": json.dumps(variables), "features": json.dumps(_FEATURES)})
    ct0, tok = _env("X_CT0", "ct0"), _env("X_AUTH_TOKEN", "auth_token")
    req = urllib.request.Request(_LIST_URL + "?" + q, headers={
        "authorization": "Bearer " + _BEARER, "x-csrf-token": ct0,
        "cookie": f"auth_token={tok}; ct0={ct0}",
        "x-twitter-auth-type": "OAuth2Session", "x-twitter-active-user": "yes", "x-twitter-client-language": "en",
        "content-type": "application/json", "referer": "https://x.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0.0.0 Safari/537.36"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read(300).decode("utf-8", "replace")
        hint = f" [ct0: {_shape(ct0)}; auth_token: {_shape(tok)}]" if e.code in (401, 403) else ""
        raise RuntimeError(mask(f"HTTP {e.code} {body}") + hint) from None


def _tweet(r):
    """Gỡ lớp bọc của X, trả về (rest_id, screen_name, legacy) hoặc None."""
    r = (r or {}).get("tweet", r) if (r or {}).get("__typename") == "TweetWithVisibilityResults" else r
    if not r or "legacy" not in r:
        return None
    u = ((r.get("core") or {}).get("user_results") or {}).get("result") or {}
    name = (u.get("core") or {}).get("screen_name") or (u.get("legacy") or {}).get("screen_name") or ""
    return r.get("rest_id"), name, r["legacy"], r


def _cookie_list(list_id, since, pages=None):
    """Đọc List X bằng cookie tài khoản phụ (secret X_AUTH_TOKEN, X_CT0), gọi thẳng API web của X. Chỉ đọc."""
    from datetime import datetime
    out, cursor = [], None
    pages = pages or (15 if os.environ.get("BACKFILL_FROM") else 3)  # lấy bù cần đọc lùi xa hơn
    for _ in range(pages):
        v = {"listId": list_id, "count": 40}
        if cursor:
            v["cursor"] = cursor
        data = _get(v)
        if data.get("errors") and not data.get("data"):
            raise RuntimeError(mask("API: " + str(data["errors"][0].get("message"))))
        ins = data["data"]["list"]["tweets_timeline"]["timeline"]["instructions"]
        entries = [e for i in ins for e in i.get("entries", [])]
        cursor, old, n = None, False, 0
        for e in entries:
            c = e.get("content") or {}
            if c.get("cursorType") == "Bottom":
                cursor = c.get("value")
            if (e.get("entryId") or "").startswith("promoted"):
                continue  # tweet quảng cáo X chèn vào List, không phải bài của thành viên
            items = [c.get("itemContent")] + [(x.get("item") or {}).get("itemContent") for x in c.get("items", [])]
            for it in items:
                if (it or {}).get("promotedMetadata"):
                    continue
                t = _tweet(((it or {}).get("tweet_results") or {}).get("result"))
                if not t:
                    continue
                tid, who, lg, _ = t
                n += 1
                d = datetime.strptime(lg["created_at"], "%a %b %d %H:%M:%S %z %Y")
                if d < since:
                    old = True
                    continue
                rt = _tweet((lg.get("retweeted_status_result") or {}).get("result"))
                src = rt or t  # link bài gốc như Nitter: trùng nhau thì gộp được
                text = src[2].get("full_text") or ""
                a = (src[2].get("display_text_range") or [0])[0]
                if a and re.fullmatch(r"(?:@\w+\s*)+", text[:a]):  # bỏ "@a @b " đầu bài trả lời: người được trả lời, không phải được nhắc
                    text = text[a:]
                ent = src[2].get("entities") or {}
                note = ((src[3].get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}
                if note.get("text"):  # bài dài: full_text bị X cắt, toàn văn nằm ở note_tweet
                    text, ent = note["text"], {**ent, "urls": (note.get("entity_set") or {}).get("urls") or []}
                for u in ent.get("urls") or []:  # t.co -> link thật
                    if u.get("url") and u.get("expanded_url"):
                        text = text.replace(u["url"], u["expanded_url"])
                for u in ent.get("media") or []:  # link ảnh/video t.co không đọc được, bỏ
                    if u.get("url"):
                        text = text.replace(u["url"], "").strip()
                out.append({"id": tid, "group_id": "x:list:" + list_id, "date": d.isoformat(), "sender": who,
                            "text": text, "raw_title": text, "link": f"https://x.com/{src[1]}/status/{src[0]}"})
        if old or not n or not cursor:
            break
    return out


def fetch(values, since, log=print, health=None):
    """values: danh sách giá trị nguồn X. Trả về danh sách tin (đã chuẩn hoá)."""
    from health import Health
    out = []
    for v in values:
        key = "x:" + v
        path = feed_path(v)
        if v.startswith("list:") and os.environ.get("X_AUTH_TOKEN") and os.environ.get("X_CT0"):
            try:
                got = _cookie_list(v[5:], since)
                if health:
                    health.ok(key, len(got))
                    health.ok("svc:x-cookie", len(got))
                out += [_tidy(m) for m in got]
                continue
            except Exception as e:  # cookie hết hạn / X đổi API: quay về Nitter
                log(f"[x] đọc bằng cookie lỗi ({type(e).__name__}: {mask(str(e))}), thử Nitter")
                if health:
                    health.fail("svc:x-cookie", type(e).__name__, mask(str(e)))
        if path is None:  # link RSS có sẵn
            got, _ = web_fetch.fetch([{"url": v, "title": "X"}], since, health=health, key_prefix="x:")
        else:
            got, ok, first_err = [], False, None
            for i, host in enumerate(host_order(health)):
                url = f"https://{host}/{path}/rss"
                # máy đầu tiên (lấy được gần nhất): chờ lâu hơn và thử lại 1 lần nếu mất kết nối
                for attempt in range(2 if i == 0 else 1):
                    tmp = Health()
                    got, _ = web_fetch.fetch([{"url": url, "title": "X"}], since, health=tmp, key_prefix="",
                                             timeout=30 if i == 0 else 15, discover_feed=False)
                    e = tmp.d.get(url, {})
                    if "ok_at" in e or e.get("kind") != "network":
                        break
                if "ok_at" in e and any("whitelist" in (m.get("text") or "").lower() for m in got):
                    e = {"kind": "blocked"}  # máy trả RSS nhưng chỉ có thông báo "chưa cho phép trình đọc RSS"
                    got = []
                if "ok_at" in e:
                    ok = True
                    if health:
                        health.ok("svc:nitter:" + host, len(got))
                    if got:
                        break
                    continue  # máy trả RSS rỗng: thử máy khác cho chắc
                if first_err is None:
                    first_err = (host, e)
                if health:
                    health.fail("svc:nitter:" + host, e.get("kind", "error"))
            if health:
                if ok:
                    health.ok(key, len(got))
                else:
                    h0, e0 = first_err or ("?", {})
                    health.fail(key, e0.get("kind", "error"), f"máy chính {h0} lỗi, các máy dự phòng cũng lỗi")
            if not ok:
                log("[x] không đọc được nguồn X lượt này (mọi máy Nitter đều lỗi)")
        out += [_tidy(m) for m in got]
    seen, uniq = set(), []
    for m in out:
        if m["uid"] not in seen:
            seen.add(m["uid"])
            uniq.append(m)
    return uniq
