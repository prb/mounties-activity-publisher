"""Parser for Mountaineers activity detail pages."""

from datetime import datetime

from lxml import html
from lxml.html import HtmlElement

from ..models import Activity, Leader, Place
from .helpers import parse_activity_date, parse_difficulty_rating

# XPath for the content div of the "Route/Place" tab on a detail page.
_PLACE_TAB_CONTENT = (
    "//div[@class='tab-title' and contains(string(.),'Route/Place')]"
    "/following-sibling::div[@class='tab-content']"
)


def parse_activity_detail(html_content: str, activity_url: str) -> Activity:
    """
    Parse activity detail page and extract all fields.

    Args:
        html_content: Raw HTML content from activity detail page
        activity_url: The URL of the activity (used as permalink)

    Returns:
        Activity object with all fields populated

    Example:
        >>> html = '<html>...</html>'
        >>> activity = parse_activity_detail(html, 'https://example.com/activity-1')
        >>> activity.title is not None
        True
    """
    tree = html.fromstring(html_content)

    # Extract basic fields
    title = extract_title(tree)
    activity_type = extract_activity_type(tree)
    description = extract_description(tree)
    activity_date = extract_activity_date(tree)
    difficulty_rating = extract_difficulty_rating(tree)

    # Extract leader information
    leader = extract_leader(tree)

    # Extract place information
    place = extract_place(tree)

    return Activity(
        activity_permalink=activity_url,
        title=title,
        description=description,
        difficulty_rating=difficulty_rating,
        activity_date=activity_date,
        place=place,
        leader=leader,
        activity_type=activity_type,
    )


def extract_title(tree: HtmlElement) -> str:
    """
    Extract activity title.

    XPath: //*[@class='documentFirstHeading']/text()
    """
    title_nodes = tree.xpath("//*[@class='documentFirstHeading']/text()")
    if not title_nodes:
        raise ValueError("Could not find activity title")

    # Join and clean whitespace
    return " ".join("".join(title_nodes).split())


def extract_activity_type(tree: HtmlElement) -> str:
    """
    Extract activity type.

    XPath: //li[label[contains(text(),'Activity Type')]]/text()
    """
    type_nodes = tree.xpath("//li[label[contains(text(),'Activity Type')]]/text()")
    if not type_nodes:
        return ""

    # Join and clean whitespace
    return " ".join("".join(type_nodes).split())


def extract_description(tree: HtmlElement) -> str:
    """
    Extract activity description.

    XPath: //p[@class='documentDescription']/text()
    """
    desc_nodes = tree.xpath("//p[@class='documentDescription']/text()")
    if not desc_nodes:
        return ""

    # Join and clean whitespace
    return " ".join("".join(desc_nodes).split())


def extract_activity_date(tree: HtmlElement) -> datetime:
    """
    Extract and parse activity date, converting from Pacific time to UTC.

    XPath: //div[@class='program-core']/ul[@class='details'][1]/li[1]/text()
    Format: %a, %b %d, %Y (e.g., "Tue, Feb 10, 2026")
    """
    date_nodes = tree.xpath("//div[@class='program-core']/ul[@class='details'][1]/li[1]/text()")
    if not date_nodes:
        raise ValueError("Could not find activity date")

    return parse_activity_date(date_nodes[0])


def extract_difficulty_rating(tree: HtmlElement) -> list[str]:
    """
    Extract difficulty rating(s).

    XPath: //div[@class='program-core']/ul[@class='details'][2]/li[1]//text()
    Returns: List of difficulty ratings (comma-delimited, whitespace trimmed)
    Note: The XPath returns text including "Difficulty:" label which needs to be stripped.
    """
    text_nodes = tree.xpath("//div[@class='program-core']/ul[@class='details'][2]/li[1]//text()")
    if not text_nodes:
        return []

    return parse_difficulty_rating("".join(text_nodes))


def extract_leader(tree: HtmlElement) -> Leader:
    """
    Extract leader information.

    XPaths:
      - Name: //div[@class='leaders']/div[@class='roster-contact']/div[not(@class)]/text()
      - Image: //div[@class='leaders']/div[@class='roster-contact']/img/@src
    """
    # Extract leader name
    name_nodes = tree.xpath(
        "//div[@class='leaders']/div[@class='roster-contact']/div[not(@class)]/text()"
    )
    if not name_nodes:
        raise ValueError("Could not find leader name")

    leader_name = name_nodes[0].strip()

    # Extract leader image URL (contains the profile URL before @@)
    img_nodes = tree.xpath("//div[@class='leaders']/div[@class='roster-contact']/img/@src")
    if not img_nodes:
        raise ValueError("Could not find leader image URL")

    img_url = img_nodes[0].strip()

    # Extract the profile URL (everything before @@)
    if "@@" in img_url:
        leader_permalink = img_url.split("@@")[0]
    else:
        # Fallback: try to construct from image URL pattern
        raise ValueError(f"Could not extract leader permalink from image URL: {img_url}")

    return Leader(
        leader_permalink=leader_permalink,
        name=leader_name,
    )


def extract_place(tree: HtmlElement) -> Place:
    """
    Extract place/route information.

    XPaths:
      - Name: <place tab content>/h3/text()
      - URL: <place tab content>//a[contains(.,'See full')]/@href

    where <place tab content> is the ``tab-content`` div following the
    ``tab-title`` div that mentions 'Route/Place'.
    """
    # Extract place name
    name_nodes = tree.xpath(f"{_PLACE_TAB_CONTENT}/h3/text()")
    if not name_nodes:
        raise ValueError("Could not find place name")

    place_name = "".join(name_nodes).strip()

    # Extract place URL
    url_nodes = tree.xpath(f"{_PLACE_TAB_CONTENT}//a[contains(.,'See full')]/@href")
    if not url_nodes:
        raise ValueError("Could not find place URL")

    place_url = url_nodes[0].strip()

    return Place(
        place_permalink=place_url,
        name=place_name,
    )
