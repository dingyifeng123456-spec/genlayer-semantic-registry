# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
from dataclasses import dataclass
import json
import typing
from genlayer import *


MAX_CATEGORIES = 20
MAX_POLICY_LEN = 1000
MAX_CONTENT_SNIPPET = 3000
DEFAULT_POLICY_RUBRIC = (
    "Must describe a concrete, reproducible technical artifact or public resource "
    "with clear documentation and no spam."
)
DEFAULT_CATEGORIES_CSV = "contract,tool,research,dataset"
DEFAULT_MIN_QUALITY_SCORE = 60
DEFAULT_MAX_ENTRIES_PER_AUTHOR = 5


@allow_storage
@dataclass
class RegistryEntry:
    slug: str
    author: Address
    title: str
    source_url: str
    claimed_category: str
    assigned_category: str
    status: str  # VERIFIED | REJECTED | REVOKED
    quality_score: u256
    status_reason: str
    challenge_count: u256


def _validate_slug(slug: str) -> str:
    cleaned = slug.strip().lower()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("slug must be 1..64 characters")
    for ch in cleaned:
        if not (ch.isalnum() or ch in ("-", "_")):
            raise ValueError("slug must only contain lowercase alphanumeric, '-', or '_'")
    return cleaned


def _validate_http_url(url: str) -> str:
    cleaned = url.strip()
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise ValueError("URL must start with https:// or http://")
    if len(cleaned) > 512 or any(c.isspace() for c in cleaned):
        raise ValueError("URL is invalid or too long")
    return cleaned


def _strip_code_fences(raw: str) -> str:
    text = raw.strip()
    fence = "```"
    if text.startswith(fence):
        lines = text.splitlines()
        if lines and lines[0].startswith(fence):
            lines = lines[1:]
        if lines and lines[-1].strip() == fence:
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class SemanticRegistry(gl.Contract):
    """Consensus-verified content & metadata registry with anti-spam gates and live URL re-challenge."""

    owner: Address
    policy_rubric: str
    allowed_categories_csv: str
    min_quality_score: u256
    max_entries_per_author: u256
    slugs: DynArray[str]
    entries: TreeMap[str, RegistryEntry]
    url_to_slug: TreeMap[str, str]
    author_counts: TreeMap[Address, u256]

    def __init__(
        self,
        policy_rubric: str = DEFAULT_POLICY_RUBRIC,
        allowed_categories_csv: str = DEFAULT_CATEGORIES_CSV,
        min_quality_score: int = DEFAULT_MIN_QUALITY_SCORE,
        max_entries_per_author: int = DEFAULT_MAX_ENTRIES_PER_AUTHOR,
    ):
        rubric = policy_rubric.strip() or DEFAULT_POLICY_RUBRIC
        if len(rubric) > MAX_POLICY_LEN:
            raise ValueError("policy_rubric must be 1..1000 characters")
        raw_cats = allowed_categories_csv.strip() or DEFAULT_CATEGORIES_CSV
        cats = [c.strip().lower() for c in raw_cats.split(",") if c.strip()]
        if not cats or len(cats) > MAX_CATEGORIES:
            raise ValueError("allowed_categories_csv must specify 1..20 categories")
        score_min = DEFAULT_MIN_QUALITY_SCORE if min_quality_score == 0 else min_quality_score
        author_max = DEFAULT_MAX_ENTRIES_PER_AUTHOR if max_entries_per_author == 0 else max_entries_per_author
        if score_min < 1 or score_min > 100:
            raise ValueError("min_quality_score must be between 1 and 100")
        if author_max < 1 or author_max > 100:
            raise ValueError("max_entries_per_author must be between 1 and 100")

        self.owner = gl.message.sender_address
        self.policy_rubric = rubric
        self.allowed_categories_csv = ",".join(cats)
        self.min_quality_score = u256(score_min)
        self.max_entries_per_author = u256(author_max)

    @gl.public.write
    def update_policy(
        self,
        policy_rubric: str,
        allowed_categories_csv: str,
        min_quality_score: int,
        max_entries_per_author: int,
    ) -> None:
        if gl.message.sender_address != self.owner:
            raise PermissionError("Only contract owner can update registry policy")
        rubric = policy_rubric.strip()
        if not rubric or len(rubric) > MAX_POLICY_LEN:
            raise ValueError("policy_rubric must be 1..1000 characters")
        cats = [c.strip().lower() for c in allowed_categories_csv.split(",") if c.strip()]
        if not cats or len(cats) > MAX_CATEGORIES:
            raise ValueError("allowed_categories_csv must specify 1..20 categories")
        if min_quality_score < 1 or min_quality_score > 100:
            raise ValueError("min_quality_score must be between 1 and 100")
        if max_entries_per_author < 1 or max_entries_per_author > 100:
            raise ValueError("max_entries_per_author must be between 1 and 100")

        self.policy_rubric = rubric
        self.allowed_categories_csv = ",".join(cats)
        self.min_quality_score = u256(min_quality_score)
        self.max_entries_per_author = u256(max_entries_per_author)

    @gl.public.write
    def submit_entry(
        self,
        slug: str,
        title: str,
        source_url: str,
        claimed_category: str,
    ) -> str:
        clean_slug = _validate_slug(slug)
        clean_url = _validate_http_url(source_url)
        clean_title = title.strip()
        if not clean_title or len(clean_title) > 140:
            raise ValueError("title must be 1..140 characters")
        clean_cat = claimed_category.strip().lower()
        allowed = self.allowed_categories_csv.split(",")
        if clean_cat not in allowed:
            raise ValueError(f"claimed_category must be one of: {self.allowed_categories_csv}")

        sender = gl.message.sender_address
        is_resubmit = False
        if clean_slug in self.entries:
            existing = self.entries[clean_slug]
            if existing.status != "REJECTED" or existing.author != sender:
                raise ValueError(f"Slug '{clean_slug}' is already occupied")
            is_resubmit = True
            if existing.source_url != clean_url and clean_url in self.url_to_slug:
                raise ValueError("source_url is already registered under another slug")
        else:
            if clean_url in self.url_to_slug:
                raise ValueError("source_url is already registered under another slug")
            current_count = int(self.author_counts.get(sender, u256(0)))
            if current_count >= int(self.max_entries_per_author):
                raise ValueError("Author has reached max_entries_per_author quota")

        verdict = self._evaluate_source(clean_title, clean_url, clean_cat)
        accepted = (
            bool(verdict["compliant"])
            and int(verdict["quality_score"]) >= int(self.min_quality_score)
        )
        new_status = "VERIFIED" if accepted else "REJECTED"

        entry = RegistryEntry(
            slug=clean_slug,
            author=sender,
            title=clean_title,
            source_url=clean_url,
            claimed_category=clean_cat,
            assigned_category=verdict["category"],
            status=new_status,
            quality_score=u256(int(verdict["quality_score"])),
            status_reason=verdict["reason"],
            challenge_count=u256(0) if not is_resubmit else self.entries[clean_slug].challenge_count,
        )

        if is_resubmit:
            old_url = self.entries[clean_slug].source_url
            if old_url != clean_url and old_url in self.url_to_slug:
                del self.url_to_slug[old_url]
        else:
            self.slugs.append(clean_slug)
            self.author_counts[sender] = u256(int(self.author_counts.get(sender, u256(0))) + 1)

        self.entries[clean_slug] = entry
        self.url_to_slug[clean_url] = clean_slug
        return new_status

    @gl.public.write
    def challenge_entry(self, slug: str) -> str:
        clean_slug = _validate_slug(slug)
        if clean_slug not in self.entries:
            raise ValueError(f"Unknown slug '{clean_slug}'")
        entry = self.entries[clean_slug]
        if entry.status != "VERIFIED":
            raise ValueError("Only VERIFIED entries can be challenged")

        entry.challenge_count = u256(int(entry.challenge_count) + 1)
        try:
            verdict = self._evaluate_source(entry.title, entry.source_url, entry.claimed_category)
            still_valid = (
                bool(verdict["compliant"])
                and int(verdict["quality_score"]) >= int(self.min_quality_score)
            )
            if still_valid:
                entry.quality_score = u256(int(verdict["quality_score"]))
                entry.assigned_category = verdict["category"]
                entry.status_reason = f"Challenge upheld: {verdict['reason']}"[:180]
            else:
                entry.status = "REVOKED"
                entry.quality_score = u256(int(verdict["quality_score"]))
                entry.status_reason = f"Revoked on challenge: {verdict['reason']}"[:180]
        except ValueError as exc:
            entry.status = "REVOKED"
            entry.status_reason = f"Revoked on challenge: {str(exc)}"[:180]

        self.entries[clean_slug] = entry
        return entry.status

    @gl.public.write
    def revoke_entry(self, slug: str, reason: str) -> None:
        if gl.message.sender_address != self.owner:
            raise PermissionError("Only contract owner can directly revoke an entry")
        clean_slug = _validate_slug(slug)
        if clean_slug not in self.entries:
            raise ValueError(f"Unknown slug '{clean_slug}'")
        clean_reason = reason.strip()[:180]
        if not clean_reason:
            raise ValueError("Revocation reason must not be empty")
        entry = self.entries[clean_slug]
        entry.status = "REVOKED"
        entry.status_reason = clean_reason
        self.entries[clean_slug] = entry

    def _evaluate_source(self, title: str, source_url: str, claimed_category: str) -> dict[str, typing.Any]:
        # Stage 1: Deterministic reachability + content fetch check across validators.
        def check_live_source() -> str:
            resp = gl.nondet.web.get(source_url)
            if not (200 <= int(resp.status) < 300):
                return f"HTTP_ERROR:{int(resp.status)}"
            body = resp.body.decode("utf-8", errors="replace").strip()
            if len(body) < 20:
                return "EMPTY_CONTENT"
            return "REACHABLE"

        reachability = gl.eq_principle.strict_eq(check_live_source)
        if reachability != "REACHABLE":
            raise ValueError(f"Source URL check failed ({reachability})")

        rubric = self.policy_rubric
        allowed_csv = self.allowed_categories_csv
        cutoff = int(self.min_quality_score)

        # Stage 2: Comparative LLM policy evaluation over rendered page content.
        def evaluate_policy() -> str:
            rendered = gl.nondet.web.render(source_url, mode="text").strip()[:MAX_CONTENT_SNIPPET]
            prompt = (
                f"Evaluate whether the submitted entry complies with the registry policy.\n"
                f"Title: {title}\n"
                f"Claimed category: {claimed_category}\n"
                f"Allowed categories: {allowed_csv}\n"
                f"Minimum passing quality_score cutoff: {cutoff}\n"
                f"Policy rubric: {rubric}\n"
                f"Fetched page excerpt:\n{rendered}\n\n"
                "Respond ONLY with valid JSON matching:\n"
                '{"compliant": true | false, "category": "<one allowed category>", '
                '"quality_score": <integer 0..100>, "passes_cutoff": true | false, '
                '"reason": "<concise explanation under 140 chars>"}\n'
                f"Set passes_cutoff to true if and only if compliant is true and quality_score >= {cutoff}."
            )
            raw = gl.nondet.exec_prompt(prompt)
            parsed_local = json.loads(_strip_code_fences(raw))
            local_compliant = bool(parsed_local.get("compliant", False))
            local_cat = str(parsed_local.get("category", "")).strip().lower()
            local_score = int(parsed_local.get("quality_score", 0))
            local_reason = str(parsed_local.get("reason", "")).strip()[:160]
            return json.dumps(
                {
                    "compliant": local_compliant,
                    "category": local_cat,
                    "quality_score": local_score,
                    "passes_cutoff": bool(local_compliant and local_score >= cutoff),
                    "reason": local_reason,
                },
                sort_keys=True,
            )

        raw_eval = gl.eq_principle.prompt_comparative(
            evaluate_policy,
            f"Both evaluations must agree on 'compliant' (exact boolean), "
            f"'passes_cutoff' (exact boolean: whether compliant is true and quality_score >= {cutoff}), "
            f"'category' (exact string), and 'quality_score' within +/- 10 points. "
            f"Evaluations on opposite sides of the {cutoff} cutoff (one >= {cutoff} and one < {cutoff}) DO NOT agree.",
        )

        parsed = json.loads(_strip_code_fences(raw_eval))
        compliant = bool(parsed.get("compliant", False))
        category = str(parsed.get("category", "")).strip().lower()
        allowed = allowed_csv.split(",")
        if category not in allowed:
            raise ValueError(f"Consensus returned invalid category: {category}")
        score = int(parsed.get("quality_score", 0))
        if score < 0 or score > 100:
            raise ValueError(f"quality_score out of range: {score}")
        if "passes_cutoff" in parsed and bool(parsed["passes_cutoff"]) != (compliant and score >= cutoff):
            raise ValueError("Inconsistent passes_cutoff flag in evaluation")
        reason = str(parsed.get("reason", "")).strip()[:160]
        if not reason:
            raise ValueError("Evaluation reason must not be empty")

        return {
            "compliant": compliant,
            "category": category,
            "quality_score": score,
            "reason": reason,
        }

    @gl.public.view
    def is_verified(self, slug: str) -> bool:
        clean_slug = _validate_slug(slug)
        if clean_slug not in self.entries:
            return False
        return self.entries[clean_slug].status == "VERIFIED"

    @gl.public.view
    def get_entry(self, slug: str) -> dict[str, typing.Any]:
        clean_slug = _validate_slug(slug)
        if clean_slug not in self.entries:
            raise ValueError(f"Unknown slug '{clean_slug}'")
        e = self.entries[clean_slug]
        return {
            "slug": e.slug,
            "author": str(e.author),
            "title": e.title,
            "source_url": e.source_url,
            "claimed_category": e.claimed_category,
            "assigned_category": e.assigned_category,
            "status": e.status,
            "quality_score": int(e.quality_score),
            "status_reason": e.status_reason,
            "challenge_count": int(e.challenge_count),
        }

    @gl.public.view
    def list_entries(self, status_filter: str = "") -> list[str]:
        filt = status_filter.strip().upper()
        out = []
        for i in range(len(self.slugs)):
            s = self.slugs[i]
            if not filt or self.entries[s].status == filt:
                out.append(s)
        return out

    @gl.public.view
    def get_policy(self) -> dict[str, typing.Any]:
        return {
            "owner": str(self.owner),
            "policy_rubric": self.policy_rubric,
            "allowed_categories": self.allowed_categories_csv.split(","),
            "min_quality_score": int(self.min_quality_score),
            "max_entries_per_author": int(self.max_entries_per_author),
        }
