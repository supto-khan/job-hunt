"""Web Discovery Source — discovers new companies hiring remotely for Supto's stack
via search-engine dorks (DuckDuckGo HTML) and pulls full job listings directly
from their Greenhouse, Lever, and Ashby public JSON APIs.
"""

import asyncio
import os
import re
from urllib.parse import unquote, urlparse, parse_qs
import httpx
from bs4 import BeautifulSoup
from sources.base import BaseSource
from core.models import Job


class WebDiscoverySource(BaseSource):
    name = "web_discovery"

    SERPER_URL = "https://google.serper.dev/search"

    # Targeted dorks for Supto's strict tech stack + remote / BD-friendly across 8 ATS platforms
    DORKS = [
        "site:boards.greenhouse.io angular remote",
        "site:boards.greenhouse.io react remote",
        "site:boards.greenhouse.io laravel remote",
        "site:jobs.lever.co angular remote",
        "site:jobs.lever.co react remote",
        "site:jobs.ashbyhq.com react remote",
        "site:jobs.ashbyhq.com angular remote",
        "site:apply.workable.com angular remote",
        "site:apply.workable.com react remote",
        "site:apply.workable.com laravel remote",
        "site:jobs.smartrecruiters.com angular remote",
        "site:jobs.smartrecruiters.com react remote",
        "site:recruitee.com angular OR react OR laravel remote",
        "site:breezy.hr angular OR react OR laravel remote",
        "site:bamboohr.com/careers angular OR react OR nodejs remote",
    ]

    async def fetch(self) -> list[Job]:
        api_key = os.getenv("SERPER_API_KEY", "").strip()
        if not api_key:
            return []

        discovered_urls: list[str] = []
        headers = {
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=20, headers=headers) as client:
            for dork in self.DORKS:
                try:
                    resp = await client.post(
                        self.SERPER_URL,
                        json={"q": dork, "num": 10},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        for item in data.get("organic", []):
                            link = item.get("link") or ""
                            if link.startswith("http"):
                                discovered_urls.append(link)
                except Exception:
                    pass
                await asyncio.sleep(0.3)

        gh_tokens, lever_slugs, ashby_slugs, workable_slugs, sr_slugs, recruitee_slugs, breezy_slugs, bamboo_slugs = self._classify_ats_targets(discovered_urls)

        sem = asyncio.Semaphore(5)
        tasks = []
        for token in gh_tokens:
            tasks.append(self._fetch_greenhouse_board(token, sem))
        for slug in lever_slugs:
            tasks.append(self._fetch_lever_board(slug, sem))
        for slug in ashby_slugs:
            tasks.append(self._fetch_ashby_board(slug, sem))
        for slug in workable_slugs:
            tasks.append(self._fetch_workable_board(slug, sem))
        for slug in sr_slugs:
            tasks.append(self._fetch_smartrecruiters_board(slug, sem))
        for slug in recruitee_slugs:
            tasks.append(self._fetch_recruitee_board(slug, sem))
        for slug in breezy_slugs:
            tasks.append(self._fetch_breezy_board(slug, sem))
        for slug in bamboo_slugs:
            tasks.append(self._fetch_bamboohr_board(slug, sem))

        if not tasks:
            return []

        results = await asyncio.gather(*tasks, return_exceptions=True)
        jobs: list[Job] = []
        seen_urls: set[str] = set()
        for res in results:
            if isinstance(res, list):
                for j in res:
                    if j.url and j.url not in seen_urls:
                        seen_urls.add(j.url)
                        jobs.append(j)
        return jobs

    def _extract_ddg_urls(self, html: str) -> list[str]:
        urls: list[str] = []
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("a.result__a, a.result__url"):
            href = a.get("href") or ""
            if "uddg=" in href:
                qs = parse_qs(urlparse(href).query)
                if "uddg" in qs:
                    href = unquote(qs["uddg"][0])
            if href.startswith("http"):
                urls.append(href)
        return urls

    def _classify_ats_targets(self, urls: list[str]) -> tuple[set[str], set[str], set[str], set[str], set[str], set[str], set[str], set[str]]:
        gh_tokens: set[str] = set()
        lever_slugs: set[str] = set()
        ashby_slugs: set[str] = set()
        workable_slugs: set[str] = set()
        sr_slugs: set[str] = set()
        recruitee_slugs: set[str] = set()
        breezy_slugs: set[str] = set()
        bamboo_slugs: set[str] = set()

        for u in urls:
            try:
                parsed = urlparse(u)
                host = (parsed.netloc or "").lower()
                parts = [p for p in parsed.path.split("/") if p]

                # Subdomain-based ATS: {slug}.recruitee.com, {slug}.breezy.hr, {slug}.bamboohr.com
                sub = host.split(".")[0] if "." in host else ""
                if host.endswith(".recruitee.com") and sub and sub != "www" and re.match(r"^[a-z0-9_-]{2,60}$", sub):
                    recruitee_slugs.add(sub)
                    continue
                if host.endswith(".breezy.hr") and sub and sub not in ("www", "app") and re.match(r"^[a-z0-9_-]{2,60}$", sub):
                    breezy_slugs.add(sub)
                    continue
                if host.endswith(".bamboohr.com") and sub and sub not in ("www", "app") and re.match(r"^[a-z0-9_-]{2,60}$", sub):
                    bamboo_slugs.add(sub)
                    continue

                if not parts:
                    continue
                slug = parts[0].strip().lower()
                if not re.match(r"^[a-z0-9_-]{2,60}$", slug):
                    continue

                if "greenhouse.io" in host:
                    gh_tokens.add(slug)
                elif "jobs.lever.co" in host:
                    lever_slugs.add(slug)
                elif "jobs.ashbyhq.com" in host:
                    ashby_slugs.add(slug)
                elif "apply.workable.com" in host:
                    workable_slugs.add(slug)
                elif "jobs.smartrecruiters.com" in host:
                    sr_slugs.add(slug)
            except Exception:
                continue

        return gh_tokens, lever_slugs, ashby_slugs, workable_slugs, sr_slugs, recruitee_slugs, breezy_slugs, bamboo_slugs

    async def _fetch_greenhouse_board(self, token: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("jobs", []):
            loc = (item.get("location") or {}).get("name") or "Remote"
            jobs.append(Job(
                title=item.get("title") or "",
                company=token.replace("-", " ").title(),
                location=loc,
                description=item.get("content") or "",
                url=item.get("absolute_url") or "",
                source=f"discovery:greenhouse:{token}",
                posted_date=item.get("updated_at") or "",
            ))
        return jobs

    async def _fetch_lever_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    items = r.json()
            except Exception:
                return []

        if not isinstance(items, list):
            return []

        jobs: list[Job] = []
        for item in items:
            cats = item.get("categories") or {}
            loc = cats.get("location") or "Remote"
            desc = item.get("descriptionPlain") or item.get("description") or ""
            jobs.append(Job(
                title=item.get("text") or "",
                company=slug.replace("-", " ").title(),
                location=loc,
                description=desc,
                url=item.get("hostedUrl") or "",
                source=f"discovery:lever:{slug}",
                posted_date=str(item.get("createdAt") or ""),
            ))
        return jobs

    async def _fetch_ashby_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("jobs", []):
            loc = item.get("location") or "Remote"
            jobs.append(Job(
                title=item.get("title") or "",
                company=slug.replace("-", " ").title(),
                location=loc,
                description=item.get("descriptionPlain") or item.get("descriptionHtml") or "",
                url=item.get("jobUrl") or item.get("applyUrl") or "",
                source=f"discovery:ashby:{slug}",
                posted_date=item.get("publishedAt") or "",
            ))
        return jobs

    async def _fetch_workable_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://apply.workable.com/api/v3/accounts/{slug}/jobs"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.post(url, json={"query": "", "location": [], "department": [], "worktype": [], "remote": []})
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("results", []):
            shortcode = item.get("shortcode") or ""
            job_url = f"https://apply.workable.com/{slug}/j/{shortcode}/" if shortcode else ""
            loc_obj = item.get("location") or {}
            loc = loc_obj.get("city") or loc_obj.get("country") or ("Remote" if item.get("remote") else "")
            if item.get("remote") and "remote" not in str(loc).lower():
                loc = f"Remote ({loc})" if loc else "Remote"
            jobs.append(Job(
                title=item.get("title") or "",
                company=slug.replace("-", " ").title(),
                location=loc or "Remote",
                description=item.get("description") or "",
                url=job_url,
                source=f"discovery:workable:{slug}",
                posted_date=item.get("published") or "",
            ))
        return jobs

    async def _fetch_smartrecruiters_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url, params={"limit": 100})
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("content", []):
            loc_obj = item.get("location") or {}
            loc = loc_obj.get("city") or loc_obj.get("country") or "Remote"
            if loc_obj.get("remote"):
                loc = f"Remote ({loc})" if loc and loc != "Remote" else "Remote"
            job_id = item.get("id") or ""
            job_url = f"https://jobs.smartrecruiters.com/{slug}/{job_id}" if job_id else ""
            jobs.append(Job(
                title=item.get("name") or "",
                company=(item.get("company") or {}).get("name") or slug.replace("-", " ").title(),
                location=loc,
                description=item.get("jobAd", {}).get("sections", {}).get("jobDescription", {}).get("text", "") if isinstance(item.get("jobAd"), dict) else "",
                url=job_url,
                source=f"discovery:smartrecruiters:{slug}",
                posted_date=item.get("releasedDate") or "",
            ))
        return jobs

    async def _fetch_recruitee_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://{slug}.recruitee.com/api/offers/"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("offers", []):
            loc = item.get("location") or ("Remote" if item.get("remote") else "")
            if item.get("remote") and "remote" not in str(loc).lower():
                loc = f"Remote ({loc})" if loc else "Remote"
            jobs.append(Job(
                title=item.get("title") or "",
                company=slug.replace("-", " ").title(),
                location=loc or "Remote",
                description=item.get("description") or "",
                url=item.get("careers_url") or "",
                source=f"discovery:recruitee:{slug}",
                posted_date=item.get("published_at") or "",
            ))
        return jobs

    async def _fetch_breezy_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://{slug}.breezy.hr/json"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    items = r.json()
            except Exception:
                return []

        if not isinstance(items, list):
            return []

        jobs: list[Job] = []
        for item in items:
            loc_obj = item.get("location") or {}
            loc = loc_obj.get("name") or ("Remote" if loc_obj.get("is_remote") else "Remote")
            jobs.append(Job(
                title=item.get("name") or "",
                company=(item.get("company") or {}).get("name") or slug.replace("-", " ").title(),
                location=loc,
                description=item.get("description") or "",
                url=item.get("url") or "",
                source=f"discovery:breezy:{slug}",
                posted_date=item.get("published_date") or "",
            ))
        return jobs

    async def _fetch_bamboohr_board(self, slug: str, sem: asyncio.Semaphore) -> list[Job]:
        url = f"https://{slug}.bamboohr.com/careers/list"
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(url)
                    if r.status_code != 200:
                        return []
                    data = r.json()
            except Exception:
                return []

        jobs: list[Job] = []
        for item in data.get("result", []):
            job_id = item.get("id") or ""
            loc_obj = item.get("location") or {}
            loc = loc_obj.get("city") or loc_obj.get("state") or ("Remote" if item.get("isRemote") else "Remote")
            if item.get("isRemote") and "remote" not in str(loc).lower():
                loc = f"Remote ({loc})" if loc else "Remote"
            jobs.append(Job(
                title=item.get("jobOpeningName") or "",
                company=slug.replace("-", " ").title(),
                location=loc,
                description="",
                url=f"https://{slug}.bamboohr.com/careers/{job_id}" if job_id else "",
                source=f"discovery:bamboohr:{slug}",
                posted_date="",
            ))
        return jobs
