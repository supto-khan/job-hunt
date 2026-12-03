"""WorkingNomads — free public JSON API for remote development jobs.
Endpoint: https://www.workingnomads.com/api/exposed_jobs/
"""

import httpx
from sources.base import BaseSource
from core.models import Job


class WorkingNomadsSource(BaseSource):
    name = "workingnomads"
    BASE_URL = "https://www.workingnomads.com/api/exposed_jobs/"

    async def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        headers = {"User-Agent": "job-hunter/1.0 (+https://github.com/supto-khan/job-hunt)"}

        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            resp = await client.get(self.BASE_URL)
            resp.raise_for_status()
            items = resp.json()

        if not isinstance(items, list):
            return jobs

        for item in items:
            category = (item.get("category_name") or "").lower()
            if category and "development" not in category and "engineering" not in category:
                continue

            title = item.get("title") or ""
            url = item.get("url") or ""
            if not title or not url:
                continue

            jobs.append(Job(
                title=title,
                company=item.get("company_name") or "",
                location=item.get("location") or "Remote",
                description=item.get("description") or "",
                url=url,
                source=self.name,
                posted_date=item.get("pub_date") or "",
                tech_stack=item.get("tags") or "",
            ))

        return jobs
