"""WHAT WAS MADE FOR THE CLIENT IS HIS, AND IT GOES WITH HIM (the owner, 2026-12-07; the terms, section 9).

The client downloads his whole library from his own page, without asking anyone: the music, voices and sounds on his
shelves (core/audio_library) and every video and image produced for him - everything in his media folder - in their
ORIGINAL formats (the file as it was saved; nothing is converted or re-encoded).

HOW, WITHOUT BREAKING WHAT IS PROTECTED. A video never passes through our server (core/drive_download: memory, Cloud
Run's response cap, the owner's rule) and one ZIP of everything built in memory would. So `listing` gives the page
every file with the way to fetch it:
    "here"   a file our download route serves as it is (images, audio, documents up to the size cap)
    "drive"  a video, or a file over the cap: Drive's own download of the same file - the client already has access
             (the folder is in his own Drive, or shared with his address read-only when it was created)
plus his whole media folder's address, where Drive downloads the folder as one archive. The page downloads the files
one after another on one click.

ON DEPARTURE NOTHING IS DELETED (api_server._offboard_client): the closing email carries the folder's address and
says the material stays his; the JSON export carries this listing; the media folder is neither deleted nor
un-shared by the closing flow. NEVER RUN LIVE.
"""
SERVICE_NAME = "media_export"
DRIVE_DOWNLOAD = "https://drive.google.com/uc?export=download&id={id}"
DRIVE_FOLDER = "https://drive.google.com/drive/folders/{id}"


from core import drive_storage


@drive_storage.scoped
def _root(client_id: int) -> str:
    from core import drive_mirror
    return drive_mirror.client_root_id(client_id)


def folder_link(client_id: int) -> str:
    """The client's media folder, WITHOUT creating or sharing anything (an absent folder = "")."""
    try:
        root = _root(client_id)
        return DRIVE_FOLDER.format(id=root) if root else ""
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: media folder not found ({type(e).__name__})")
        return ""


def _how(mime: str, size: int, cap: int) -> str:
    from core import drive_download
    kind = drive_download.download_kind(mime or "")
    if kind == "file" and (not size or size <= cap):
        return "here"
    return "drive"


def listing(client_id: int) -> dict:
    """Every file made for the client, each with how it downloads. Raises what the reads raise."""
    from core import audio_library, drive_download, media_inventory
    cap = drive_download.max_bytes()
    files, seen = [], set()
    shelf_of = {}
    try:
        for item in audio_library.items(client_id):
            shelf_of[item.get("file_id")] = item
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: library not read ({type(e).__name__})")
    for item in media_inventory.inventory(client_id):
        fid = item.get("id")
        if item.get("origin") != "media" or not fid or fid in seen:
            continue                                  # a connected folder is the client's own Drive already
        seen.add(fid)
        shelf = shelf_of.get(fid) or {}
        how = _how(item.get("mime"), int(item.get("size") or 0), cap)
        files.append({"id": fid, "name": item.get("name", ""), "kind": shelf.get("shelf") or item.get("kind", ""),
                      "library_name": shelf.get("name") or "", "format": item.get("format", ""),
                      "size": int(item.get("size") or 0), "how": how,
                      "url": (f"/api/client/media-drive/file/{fid}" if how == "here"
                              else DRIVE_DOWNLOAD.format(id=fid))})
    for fid, shelf in shelf_of.items():         # a shelf item the folder index has not caught up with yet
        if fid and fid not in seen:
            seen.add(fid)
            files.append({"id": fid, "name": shelf.get("name", ""), "kind": shelf.get("shelf", ""),
                          "library_name": shelf.get("name", ""), "format": shelf.get("format", ""), "size": 0,
                          "how": "here", "url": f"/api/client/media-drive/file/{fid}"})
    return {"files": files, "count": len(files), "total_bytes": sum(f["size"] for f in files),
            "folder": folder_link(client_id), "max_mb": cap // (1024 * 1024)}


def for_the_archive(client_id: int) -> list:
    """The listing as it goes into the closing export (names and Drive addresses only). Never raises."""
    try:
        return [{"name": f["name"], "kind": f["kind"], "format": f["format"],
                 "drive": DRIVE_DOWNLOAD.format(id=f["id"])} for f in listing(client_id)["files"]]
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: listing not built for the archive ({type(e).__name__})")
        return []
