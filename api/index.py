from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.main import app

frontend_dir = Path(__file__).resolve().parents[1] / "frontend" / "dist"

app.mount(
    "/assets",
    StaticFiles(directory=frontend_dir / "assets", check_dir=False),
    name="frontend-assets",
)


@app.get("/favicon.png", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(frontend_dir / "favicon.png", media_type="image/png")


@app.get("/apple-touch-icon.png", include_in_schema=False)
def apple_touch_icon() -> FileResponse:
    return FileResponse(frontend_dir / "apple-touch-icon.png", media_type="image/png")


@app.get("/", include_in_schema=False)
@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str = "") -> FileResponse:
    return FileResponse(frontend_dir / "index.html")

__all__ = ["app"]
