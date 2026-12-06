"""אורי's articles are not limited to text (2026-12-07, docs/WORK-REQUESTS.md §Articles).

An article or post אורי writes for the client's site may carry an image, a video or audio. He does not make them
and he does not settle for stock: he ASKS ליאור, through `core/work_requests` (so it is recorded, checked against
the client's package and guarded against loops), and puts what comes back into the DRAFT. The draft still waits for
the client like every draft.

INSIDE THE PACKAGE, AND NOT DECORATION:
- how many pieces one article gets is the client setting `article_media_max` (default 1: the one image an article
  needs; 0 = text only). The writer's other ideas stay ideas on the record.
- each piece passes the work request's package check; a piece refused `over_package` is not made, and the article
  goes out as text - said in the result, never hidden.
- the writer never chooses a video or audio by himself (they cost far more than an image): those are made only
  when the caller asks for them by name (`extra`).

Nothing is made public on the way: the file is read from the client's own media folder and uploaded to the
client's own site (`wordpress_service.upload_media_bytes`). A failure here never fails the article. NEVER RUN LIVE.
"""
SERVICE_NAME = "article_media"
KINDS = ("image", "video", "voice", "music")
MIME = {"image": "image/png", "video": "video/mp4", "voice": "audio/mpeg", "music": "audio/mpeg"}
EXT = {"image": "png", "video": "mp4", "voice": "mp3", "music": "mp3"}
NOT_PLACED = "in the site's media library, not placed in the text"


def allowance(client_id: int) -> int:
    try:
        from core import client_settings
        return max(0, min(3, int(client_settings.get(client_id).get("article_media_max", 1))))
    except Exception:
        return 1


def _wanted(suggestions, extra) -> list:
    """What to ask for, in order: what the caller named, then the writer's FEATURED image, then his other images."""
    wanted = []
    for item in extra or []:
        if isinstance(item, dict) and item.get("kind") in KINDS and (item.get("brief") or item.get("text")):
            wanted.append({"kind": item["kind"], "params": {k: v for k, v in item.items() if k != "kind"},
                           "alt": str(item.get("alt") or "")[:200], "featured": False})
    images = [s for s in suggestions or [] if isinstance(s, dict) and str(s.get("description") or "").strip()]
    images.sort(key=lambda s: 0 if "featured" in str(s.get("placement") or "").lower() else 1)
    for n, s in enumerate(images):
        wanted.append({"kind": "image", "alt": str(s.get("alt") or "")[:200], "featured": n == 0,
                       "params": {"brief": str(s["description"])[:800], "platform": "website", "source": "auto"}})
    return wanted


def _upload(client_id: int, file_id: str, kind: str, name: str) -> dict:
    from agents import website_agent
    from core import drive_service, drive_storage, wordpress_service

    @drive_storage.scoped
    def read(client_id: int):
        return drive_service.download_file(file_id)
    connection = website_agent._get_connection(client_id)
    if not connection:
        raise RuntimeError("website not connected")
    site_url, username, app_password = website_agent._creds(connection)
    return wordpress_service.upload_media_bytes(site_url, username, app_password, read(int(client_id)),
                                                MIME[kind], f"{name}.{EXT[kind]}")


# ─── Media INSIDE the text (2026-12-07): beside the article is not in the article ────────────────
# Where each kind belongs: a narration is the article read aloud - at the top; a video or an extra image illustrates
# the body - after the opening section; music closes it. The markup is the site's own block markup, built here from an
# id and an address the SITE returned for the upload. A piece with no address is not placed, and that is said.

def _block(kind: str, media_id, url: str, title: str) -> str:
    import html
    url, media_id = html.escape(str(url or ""), quote=True), int(media_id)
    if not url.startswith("https://"):
        return ""
    if kind == "video":
        return (f'<!-- wp:video {{"id":{media_id}}} -->\n<figure class="wp-block-video"><video controls src="{url}">'
                f'</video></figure>\n<!-- /wp:video -->')
    if kind in ("voice", "music"):
        return (f'<!-- wp:audio {{"id":{media_id}}} -->\n<figure class="wp-block-audio"><audio controls src="{url}">'
                f'</audio></figure>\n<!-- /wp:audio -->')
    alt = html.escape(" ".join(str(title or "").split())[:120], quote=True)
    return (f'<!-- wp:image {{"id":{media_id},"sizeSlug":"large"}} -->\n<figure class="wp-block-image size-large">'
            f'<img src="{url}" alt="{alt}" class="wp-image-{media_id}"/></figure>\n<!-- /wp:image -->')


def place_blocks(body: str, pieces: list) -> str:
    """The article's body with each piece where it belongs. Pure text work; the tests stand on it."""
    import re
    body = str(body or "")
    top = [p["block"] for p in pieces if p["kind"] == "voice"]
    middle = [p["block"] for p in pieces if p["kind"] in ("video", "image")]
    end = [p["block"] for p in pieces if p["kind"] == "music"]
    if middle:
        heads = [m.start() for m in re.finditer(r"(<!-- wp:heading[^>]*-->\s*)?<h2[\s>]", body, re.I)]
        first_p = re.search(r"</p>\s*(<!-- /wp:paragraph -->)?", body, re.I)
        if len(heads) >= 2:
            at = heads[1]                                   # after the opening section, before the second one
        elif first_p:
            at = first_p.end()
        else:
            at = len(body)
        body = body[:at].rstrip() + "\n\n" + "\n\n".join(middle) + "\n\n" + body[at:].lstrip()
    if top:
        body = "\n\n".join(top) + "\n\n" + body.lstrip()
    if end:
        body = body.rstrip() + "\n\n" + "\n\n".join(end)
    return body.strip() + "\n"


def _post_body(client_id: int, post_id) -> str:
    """The draft's body as the site stores it (the edit view), read through the client's own connection."""
    from agents import website_agent
    from core import wordpress_service
    connection = website_agent._get_connection(client_id)
    if not connection:
        raise RuntimeError("website not connected")
    site_url, username, app_password = website_agent._creds(connection)
    post = wordpress_service.get_content(site_url, username, app_password, "post", int(post_id)) or {}
    content = post.get("content") if isinstance(post.get("content"), dict) else {}
    body = content.get("raw")
    if not isinstance(body, str) or not body.strip():
        raise RuntimeError("the draft's body could not be read")
    return body


def embed(client_id: int, post_id, title: str, pieces: list) -> dict:
    """{"placed": [media ids], "why_not": str}. One read, one write of the draft; a refused write places nothing."""
    ready = [{**p, "block": _block(p["kind"], p["media_id"], p.get("url"), title)} for p in pieces if p.get("media_id")]
    ready = [p for p in ready if p["block"]]
    if not ready:
        return {"placed": [], "why_not": "the site returned no address for the uploaded file" if pieces else ""}
    from agents import website_agent
    done = website_agent.update_content(client_id, "post", post_id,
                                        {"content": place_blocks(_post_body(client_id, post_id), ready)})
    if not done.get("success"):
        return {"placed": [], "why_not": "; ".join(done.get("errors") or [])[:200]}
    return {"placed": [p["media_id"] for p in ready], "why_not": ""}


def attach(client_id: int, post_id, title: str, suggestions=None, extra=None) -> dict:
    """{"allowed", "asked", "attached": [...], "not_made": [...]} - never raises, never fails the article."""
    out = {"allowed": allowance(client_id), "asked": 0, "attached": [], "not_made": []}
    if not post_id or not out["allowed"]:
        return out
    from core import work_requests
    featured_id, inside = None, []
    for item in _wanted(suggestions, extra)[:out["allowed"]]:
        out["asked"] += 1
        try:
            asked = work_requests.ask("uri", "lior", item["kind"], client_id, item["params"], why=f"article: {str(title)[:120]}")
            produced = asked.get("output") or {}
            if asked.get("status") != "done" or not produced.get("file_id"):
                out["not_made"].append({"kind": item["kind"], "why": asked.get("refusal") or produced.get("status")
                                        or asked.get("status") or "failed"})
                if asked.get("refusal") == "over_package":
                    break                                   # the package is the limit: nothing more is asked
                continue
            media = _upload(client_id, produced["file_id"], item["kind"], f"article-{post_id}-{out['asked']}")
            entry = {"kind": item["kind"], "media_id": media.get("id"), "request": asked.get("id")}
            if item["kind"] == "image" and item["featured"] and featured_id is None:
                featured_id = media.get("id")
                entry["as"] = "featured"
            else:
                entry["as"] = NOT_PLACED                    # until embed() below says it stands in the text
                inside.append({"kind": item["kind"], "media_id": media.get("id"), "url": media.get("source_url")})
            out["attached"].append(entry)
        except Exception as e:
            out["not_made"].append({"kind": item["kind"], "why": f"{type(e).__name__}: {str(e)[:160]}"})
    try:
        if featured_id:
            from agents import website_agent
            done = website_agent.update_content(client_id, "post", post_id, {"featured_media": featured_id})
            if not done.get("success"):
                out["not_made"].append({"kind": "placement", "why": "; ".join(done.get("errors") or [])[:200]})
    except Exception as e:
        out["not_made"].append({"kind": "placement", "why": f"{type(e).__name__}: {str(e)[:160]}"})
    try:
        if inside:
            placed = embed(client_id, post_id, title, inside)
            for entry in out["attached"]:
                if entry.get("media_id") in placed["placed"] and entry.get("as") == NOT_PLACED:
                    entry["as"] = "inside the text"
            if placed["why_not"]:
                out["not_made"].append({"kind": "placement_in_text", "why": placed["why_not"]})
    except Exception as e:
        out["not_made"].append({"kind": "placement_in_text", "why": f"{type(e).__name__}: {str(e)[:160]}"})
    if out["not_made"]:
        print(f"[{SERVICE_NAME}] client {client_id} article {post_id}: not made {out['not_made']}")
    return out
