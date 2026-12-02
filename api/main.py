from fastapi import FastAPI, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from typing import Optional
from pydantic import BaseModel
import uvicorn
import os
import shutil
from urllib.parse import urlparse
import requests
from .scraper import (
    parse_instagram,
    parse_facebook,
    parse_threads,
    parse_xiutaku,
    parse_x,
    parse_youtube,
    download_youtube,
)


def is_x_url(url: str) -> bool:
    """Return True if the URL hostname belongs to X (x.com) or Twitter (twitter.com)."""
    host = urlparse(url).netloc.lower().split(':')[0]
    return (
        host in ('x.com', 'twitter.com')
        or host.endswith('.x.com')
        or host.endswith('.twitter.com')
    )


def is_youtube_url(url: str) -> bool:
    """Return True if the URL hostname belongs to YouTube (youtube.com or youtu.be)."""
    host = urlparse(url).netloc.lower().split(':')[0]
    return (
        host in ('youtube.com', 'youtu.be')
        or host.endswith('.youtube.com')
    )

app = FastAPI()

# Mount static files
app.mount("/static", StaticFiles(directory="api/static"), name="static")
templates = Jinja2Templates(directory="api/templates")

# PWA Support: Serve manifest and sw from root
@app.get("/manifest.json")
async def get_manifest():
    return FileResponse("api/static/manifest.json", media_type="application/json")

@app.get("/sw.js")
async def get_sw():
    return FileResponse("api/static/sw.js", media_type="application/javascript")

class URLRequest(BaseModel):
    url: str
    cookies: Optional[str] = None  # Optional: "sessionid=xxx; csrftoken=yyy"


class YouTubeDownloadRequest(BaseModel):
    url: str
    format: str = "mp4"
    quality: str = "720"
    cookies: Optional[str] = None

@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

@app.post("/api/analyze")
async def analyze_url(request: URLRequest):
    url = request.url
    cookies = request.cookies
    print(f"Analyzing: {url}")
    if cookies:
        print("Using provided cookies for authentication")
    
    try:
        if "instagram.com" in url:
            data = parse_instagram(url, cookies=cookies)
        elif "facebook.com" in url:
            data = parse_facebook(url, cookies=cookies)
        elif "threads.com" in url or "threads.net" in url:
            data = parse_threads(url, cookies=cookies)
        elif "xiutaku.com" in url:
            data = parse_xiutaku(url, cookies=cookies)
        elif is_x_url(url):
            data = parse_x(url, cookies=cookies)
        elif is_youtube_url(url):
            data = parse_youtube(url, cookies=cookies)
        else:
            raise HTTPException(status_code=400, detail="Unsupported URL")
            
        if not data:
            raise HTTPException(status_code=400, detail='Failed to parse')
        if data.get('error'):
            raise HTTPException(status_code=400, detail=data['error'])
            
        return data
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/proxy_download")
async def proxy_download(url: str, name: str = None, inline: bool = False):
    """
    Proxy the download to avoid CORS/Referer issues on the client side.
    """
    try:
        # Mimic a browser request - set Referer based on download source
        parsed_host = urlparse(url).netloc.lower().split(':')[0]
        if "xiutaku.com" in url:
            referer = "https://xiutaku.com/"
        elif "facebook.com" in url or "fbcdn.net" in url:
            referer = "https://www.facebook.com/"
        elif (
            parsed_host == "twimg.com"
            or parsed_host.endswith(".twimg.com")
            or parsed_host in ("x.com", "twitter.com")
            or parsed_host.endswith(".x.com")
            or parsed_host.endswith(".twitter.com")
        ):
            referer = "https://x.com/"
        else:
            referer = "https://www.instagram.com/"
        
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": referer
        }
        
        r = requests.get(url, headers=headers, stream=True)
        r.raise_for_status()
        
        # Determine filename
        content_type = r.headers.get("content-type", "")
        ext = "mp4" if "video" in content_type else "jpg"
        if not name:
            filename = f"download.{ext}"
        else:
            filename = name if name.endswith(f".{ext}") else f"{name}.{ext}"

        disposition = "inline" if inline else f"attachment; filename={filename}"

        return StreamingResponse(
            r.iter_content(chunk_size=8192),
            media_type=content_type,
            headers={"Content-Disposition": disposition}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _build_youtube_file_response(url: str, fmt: str, quality: str, cookies: Optional[str] = None) -> FileResponse:
    """Validate inputs, download/convert YouTube media, and return a cleanup-backed FileResponse."""
    if not is_youtube_url(url):
        raise HTTPException(status_code=400, detail="Unsupported YouTube URL")
    fmt_clean = (fmt or "mp4").lower().strip()
    if fmt_clean not in ("mp4", "mp3"):
        raise HTTPException(status_code=400, detail="Unsupported format. Use 'mp4' or 'mp3'.")

    try:
        file_path, filename, media_type, tmp_dir = download_youtube(
            url, fmt=fmt_clean, quality=quality, cookies=cookies
        )
        return FileResponse(
            path=file_path,
            media_type=media_type,
            filename=filename,
            background=BackgroundTask(shutil.rmtree, tmp_dir, True),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/youtube_download")
def youtube_download_post(request: YouTubeDownloadRequest):
    """Download YouTube media as MP4 or MP3 via POST (supports cookies in body)."""
    return _build_youtube_file_response(
        request.url, request.format, request.quality, cookies=request.cookies
    )


@app.get("/api/youtube_download")
def youtube_download_get(url: str, format: str = "mp4", quality: str = "720"):
    """Download YouTube media as MP4 or MP3 via GET query params."""
    return _build_youtube_file_response(url, format, quality)

if __name__ == "__main__":
    uvicorn.run("api.main:app", host="0.0.0.0", port=8000, reload=True)
