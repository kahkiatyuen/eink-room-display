"""Rendered screen images on disk, named by content hash."""

import os
import time

from app.config import get_settings


def image_dir() -> str:
    path = os.path.join(get_settings().data_dir, "images")
    os.makedirs(path, exist_ok=True)
    return path


def save_image(data: bytes, name: str) -> str:
    path = os.path.join(image_dir(), f"{name}.png")
    if not os.path.exists(path):
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    return path


def prune_images(max_age_hours: int = 48) -> int:
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    for name in os.listdir(image_dir()):
        path = os.path.join(image_dir(), name)
        if os.path.getmtime(path) < cutoff:
            os.remove(path)
            removed += 1
    return removed
