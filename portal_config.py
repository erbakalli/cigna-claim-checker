"""Cigna settings and browser launch, independent of claim-search rules."""
import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit
from kantime_engine.api import BrowserSpec
from kantime_engine.browser import BrowserSession
from kantime_engine.cancellation import CancellationToken
from kantime_engine.paths import ApplicationPaths

PROJECT_DIR = Path(__file__).resolve().parent
from runtime_paths import LOCAL_ROOT as LOCAL_DIR
SETTINGS_PATH = LOCAL_DIR / "settings.json"
BROWSER_MODES = ("Separate automation window", "Use my open Edge")
PROCESSING_MODES = ('Row by row',)


@dataclass(frozen=True)
class PortalSettings:
    search_url: str = "https://cignaforhcp.cigna.com/app/claim/search"
    dashboard_url: str = "https://cignaforhcp.cigna.com/app/dashboard"
    browser_mode: str = BROWSER_MODES[0]
    batch_size: int | None = 10
    processing_mode: str = PROCESSING_MODES[0]

    def validate(self):
        for label, url in (("Claim search", self.search_url), ("Dashboard", self.dashboard_url)):
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or
                    parsed.username or parsed.password or any(c.isspace() for c in url)):
                raise ValueError(f"{label} must be a valid HTTPS URL without credentials.")
            # Accessing port also validates malformed port values.
            parsed.port
        if self.browser_mode not in BROWSER_MODES:
            raise ValueError("Choose a supported browser mode.")
        if self.processing_mode not in PROCESSING_MODES:
            raise ValueError('Only Row by row processing is supported.')
        if self.batch_size is not None and (type(self.batch_size) is not int or not 1 <= self.batch_size <= 1000):
            raise ValueError("Claims per batch must be between 1 and 1000, or blank for all.")


def load_settings(path=SETTINGS_PATH):
    if not path.exists():
        return PortalSettings()
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        # Migrate the removed option without losing browser or URL preferences.
        if isinstance(values, dict) and values.get('processing_mode') == 'By patient':
            values['processing_mode'] = PROCESSING_MODES[0]
        settings = PortalSettings(**values)
        settings.validate()
        return settings
    except (OSError, TypeError, ValueError) as error:
        raise ValueError(f"Could not read portal settings: {error}") from error


def save_settings(settings, path=SETTINGS_PATH):
    settings.validate()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def find_edge():
    from kantime_engine.browser import find_edge_executable
    return Path(find_edge_executable())


def open_portal(settings, *, dashboard=False):
    settings.validate()
    url = settings.dashboard_url if dashboard else settings.search_url
    if settings.browser_mode == BROWSER_MODES[0]:
        # Keep all engine state isolated from Waystar and retain the old Cigna login.
        spec = BrowserSpec(
            profile_id="cigna", start_url=url,
            page_url_patterns=(settings.search_url, settings.dashboard_url),
            legacy_profile_dir=str(LOCAL_DIR / "edge-profile"),
            login_instructions="Sign in to Cigna and complete MFA in Edge.")
        session = BrowserSession(spec, CancellationToken(),
                                 ApplicationPaths("cigna-claims", "engine", base=LOCAL_DIR))
        session.open_window()
        return session
    subprocess.Popen([str(find_edge()), url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None
