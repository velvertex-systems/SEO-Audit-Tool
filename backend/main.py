
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl
from bs4 import BeautifulSoup
from urllib.parse import urlparse, urljoin
import requests
import socket
import ipaddress
import time
from datetime import datetime, timezone

app = FastAPI(title="Key2Biz SEO Audit API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AuditRequest(BaseModel):
    url: HttpUrl


def validate_public_url(url):
    parsed = urlparse(str(url))

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(400, "Only HTTP and HTTPS URLs are allowed.")

    hostname = parsed.hostname

    if not hostname:
        raise HTTPException(400, "Invalid website URL.")

    if hostname.lower() == "localhost":
        raise HTTPException(400, "Local websites are not allowed.")

    try:
        addresses = socket.getaddrinfo(hostname, None)
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if not ip.is_global:
                raise HTTPException(
                    400, "Private or local network addresses are not allowed."
                )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Website address could not be resolved.")

    return parsed


def fetch_website(url):
    session = requests.Session()
    session.trust_env = False

    headers = {
        "User-Agent": "Key2BizSEOAuditBot/1.0"
    }

    current_url = str(url)

    for _ in range(5):
        validate_public_url(current_url)

        try:
            response = session.get(
                current_url,
                headers=headers,
                timeout=15,
                allow_redirects=False,
                stream=True
            )
        except requests.RequestException:
            session.close()
            raise HTTPException(
                502, "Unable to access this website."
            )

        if response.is_redirect:
            location = response.headers.get("Location")
            response.close()

            if not location:
                session.close()
                raise HTTPException(502, "Invalid website redirect.")

            current_url = urljoin(current_url, location)
            continue

        if response.status_code >= 400:
            response.close()
            session.close()
            raise HTTPException(
                502, f"Website returned HTTP {response.status_code}."
            )

        content_type = response.headers.get("Content-Type", "")

        if "text/html" not in content_type.lower():
            response.close()
            session.close()
            raise HTTPException(
                400, "The provided URL does not return an HTML page."
            )

        content = bytearray()

        try:
            for chunk in response.iter_content(chunk_size=8192):
                content.extend(chunk)

                if len(content) > 2 * 1024 * 1024:
                    raise HTTPException(
                        413, "Website HTML is too large to analyze."
                    )

            elapsed = response.elapsed.total_seconds()

        except HTTPException:
            response.close()
            session.close()
            raise
        except Exception:
            response.close()
            session.close()
            raise HTTPException(502, "Could not read website content.")

        response.close()
        session.close()

        return (
            current_url,
            bytes(content),
            elapsed
        )

    session.close()
    raise HTTPException(502, "Too many website redirects.")


def calculate_score(checks):
    total = sum(checks.values())
    maximum = len(checks) * 100
    return round((total / maximum) * 100)


def analyze_website(url):
    final_url, html, load_time = fetch_website(url)

    soup = BeautifulSoup(html, "html.parser")
    parsed = urlparse(final_url)

    # Extract SEO elements
    title_tag = soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else ""

    description_tag = soup.find(
        "meta",
        attrs={"name": lambda x: x and x.lower() == "description"}
    )
    description = (
        description_tag.get("content", "").strip()
        if description_tag else ""
    )

    h1_tags = soup.find_all("h1")
    h2_tags = soup.find_all("h2")

    images = soup.find_all("img")
    images_with_alt = [
        img for img in images
        if img.get("alt") is not None and img.get("alt").strip()
    ]

    viewport = soup.find(
        "meta",
        attrs={"name": lambda x: x and x.lower() == "viewport"}
    )

    canonical = soup.find(
        "link",
        rel=lambda x: x and "canonical" in (
            x if isinstance(x, list) else [x]
        )
    )

    # Extract visible text
    for element in soup([
        "script", "style", "noscript", "svg"
    ]):
        element.decompose()

    page_text = soup.get_text(" ", strip=True)
    word_count = len(page_text.split())

    # Check internal links
    links = soup.find_all("a", href=True)
    internal_links = []

    for link in links:
        target = urlparse(urljoin(final_url, link["href"]))
        if target.hostname == parsed.hostname:
            internal_links.append(link)

    # ON-PAGE SEO
    onpage_checks = {
        "title": 100 if 30 <= len(title) <= 60 else (50 if title else 0),
        "description": 100 if 120 <= len(description) <= 160 else (50 if description else 0),
        "h1": 100 if len(h1_tags) == 1 else (50 if h1_tags else 0),
        "images": (
            round(len(images_with_alt) / len(images) * 100)
            if images else 100
        )
    }

    onpage_score = calculate_score(onpage_checks)

    # TECHNICAL SEO
    technical_checks = {
        "https": 100 if parsed.scheme == "https" else 0,
        "viewport": 100 if viewport else 0,
        "canonical": 100 if canonical else 0
    }

    technical_score = calculate_score(technical_checks)

    # CONTENT QUALITY
    content_score = (
        100 if word_count >= 600
        else 80 if word_count >= 300
        else 50 if word_count >= 100
        else 20
    )

    if not h2_tags:
        content_score = max(0, content_score - 20)

    # PERFORMANCE (basic server response measurement)
    performance_score = (
        100 if load_time <= 1
        else 85 if load_time <= 2
        else 65 if load_time <= 3
        else 40 if load_time <= 5
        else 20
    )

    # LINK STRUCTURE (not an external backlink analysis)
    link_score = (
        100 if len(internal_links) >= 5
        else 70 if len(internal_links) >= 2
        else 40
    )

    metrics = [
        {
            "id": "onPage",
            "label": "On-Page SEO",
            "icon": "search",
            "score": onpage_score
        },
        {
            "id": "technical",
            "label": "Technical SEO",
            "icon": "gear",
            "score": technical_score
        },
        {
            "id": "content",
            "label": "Content Quality",
            "icon": "file",
            "score": content_score
        },
        {
            "id": "backlinks",
            "label": "Link Structure",
            "icon": "link",
            "score": link_score
        },
        {
            "id": "performance",
            "label": "Performance",
            "icon": "gauge",
            "score": performance_score
        }
    ]

    overall_score = round(
        sum(item["score"] for item in metrics) / len(metrics)
    )

    # Generate insights
    insights = []

    if title:
        insights.append({
            "type": "success",
            "text": "Page title is present."
        })
    else:
        insights.append({
            "type": "warning",
            "text": "Add a title tag to your webpage."
        })

    if description:
        insights.append({
            "type": "success",
            "text": "Meta description is present."
        })
    else:
        insights.append({
            "type": "warning",
            "text": "Add a meta description."
        })

    if len(h1_tags) == 1:
        insights.append({
            "type": "success",
            "text": "The page has exactly one H1 heading."
        })
    else:
        insights.append({
            "type": "warning",
            "text": "Use exactly one clear H1 heading."
        })

    if parsed.scheme == "https":
        insights.append({
            "type": "success",
            "text": "Your website uses HTTPS."
        })
    else:
        insights.append({
            "type": "warning",
            "text": "Enable HTTPS to secure your website."
        })

    if images and len(images_with_alt) < len(images):
        insights.append({
            "type": "warning",
            "text": "Some images are missing alternative text."
        })

    if not viewport:
        insights.append({
            "type": "warning",
            "text": "Add a mobile viewport meta tag."
        })

    if load_time > 3:
        insights.append({
            "type": "warning",
            "text": "The initial server response is slow."
        })
    else:
        insights.append({
            "type": "success",
            "text": "The initial server response is good."
        })

    insights.append({
        "type": "warning",
        "text": "Actual backlink counts require an external backlink data provider."
    })

    return {
        "isDemo": False,
        "url": final_url,
        "completedAt": datetime.now(timezone.utc).isoformat(),
        "overallScore": overall_score,
        "metrics": metrics,
        "insights": insights
    }


@app.get("/")
def home():
    return {
        "message": "Key2Biz SEO Audit Backend is Running!"
    }


@app.post("/api/seo-audit")
def seo_audit(data: AuditRequest):
    validate_public_url(data.url)
    return analyze_website(data.url)
