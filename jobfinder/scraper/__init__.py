"""Job fetcher: pulls postings from public job-board APIs into the JobPosting table.

See JOB_DATA.md at the project root for how the data is stored and how to query it.

    from jobfinder import scraper
    scraper.refresh_all()                                   # company boards + Remotive + GitHub lists
    scraper.search_keyword_sources("data analyst", "Denver")  # keyed APIs, if configured
    scraper.ratings_for_results(companies, keys)            # Glassdoor ratings for search results
"""
from .conf import resolve_keys  # noqa: F401
from .dedupe import mark_duplicates  # noqa: F401
from .refresh import (  # noqa: F401
    is_refreshing,
    ratings_for_results,
    refresh_all,
    refresh_boards,
    refresh_company_ratings,
    refresh_github_lists,
    refresh_in_background_if_stale,
    refresh_remotive,
    search_keyword_sources,
    sync_companies_file,
)
from .sites import SiteNotSupported, add_company_site, detect_board, remove_company_site  # noqa: F401
from .sources import configured_keyword_sources  # noqa: F401
