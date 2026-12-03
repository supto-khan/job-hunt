"""Himalayas.app — free public JSON API for remote jobs.
Docs: https://himalayas.app/jobs/api
"""

import httpx
from sources.base import BaseSource
from core.models import Job


class HimalayasSource(BaseSource):
    name = "himalayas"
    BASE_URL = "https://himalayas.app/jobs/api"

    async def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        headers = {"User-Agent": "job-hunter/1.0 (+https://github.com/supto-khan/job-hunt)"}

        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            for offset in (0, 100, 200):
                try:
                    resp = await client.get(self.BASE_URL, params={"limit": 100, "offset": offset})
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    items = data.get("jobs") or []
                    if not items:
                        break

                    for item in items:
                        title = item.get("title") or ""
                        company = item.get("companyName") or ""
                        url = item.get("applicationLink") or item.get("guid") or ""
                        if not title or not url:
                            continue

                        loc_list = item.get("locationRestrictions") or []
                        if isinstance(loc_list, list) and loc_list:
                            location = ", ".join(str(x) for x in loc_list[:5])
                        else:
                            location = "Worldwide / Remote"

                        min_sal = item.get("minSalary")
                        max_sal = item.get("maxSalary")
                        currency = item.get("currency") or "USD"
                        salary = ""
                        if min_sal and max_sal:
                            salary = f"{currency} {min_sal}-{max_sal}"
                        elif min_sal:
                            salary = f"{currency} {min_sal}+"

                        categories = item.get("categories") or []
                        tech_stack = ", ".join(str(c) for c in categories[:8]) if isinstance(categories, list) else ""

                        jobs.append(Job(
                            title=title,
                            company=company,
                            location=location,
                            description=item.get("description") or item.get("excerpt") or "",
                            url=url,
                            source=self.name,
                            posted_date=str(item.get("pubDate") or ""),
                            tech_stack=tech_stack,
                            salary=salary,
                            job_type=str(item.get("employmentType") or "Full-time"),
                        ))

                    if len(items) < 100:
                        break
                except Exception:
                    break

        return jobs
