"""Reads a forum's Atom or RSS feed so new threads about PS5 stock can be alerted on.

The default feed is RedFlagDeals' Hot Deals forum, where people post Canadian drops within minutes.
"""
import gzip
import urllib.request
import xml.etree.ElementTree as ET
from typing import List

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0 Safari/537.36")


def parse(xml_text: str) -> List[dict]:
    """[{id, title, url}] from Atom or RSS text. Refuses documents that declare entities."""
    if "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        raise ValueError("feed declares a document type; refusing to parse it")
    root = ET.fromstring(xml_text)

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()
    items = []
    for node in root.iter():
        if local(node.tag) not in ("entry", "item"):
            continue
        fields = {}
        for child in node:
            name = local(child.tag)
            if name == "link":
                fields.setdefault("url", child.get("href") or (child.text or "").strip())
            elif name in ("title", "id", "guid"):
                fields.setdefault("id" if name in ("id", "guid") else "title", (child.text or "").strip())
        if fields.get("title") and fields.get("url"):
            items.append({"id": fields.get("id") or fields["url"], "title": fields["title"], "url": fields["url"]})
    return items


def fetch(url: str, timeout: int = 12) -> List[dict]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        body = reply.read()
        if reply.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    items = parse(body.decode("utf-8", "replace").lstrip("﻿"))
    if not items:
        raise ValueError("the feed had no threads")
    return items
