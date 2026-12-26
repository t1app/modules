"""The standard library's `html.parser` for a page that somebody else wrote. Reading one holds
Python's lock for the whole process, and a page made for it could take that for minutes, or
gigabytes of memory; here both are bounded for a page of a few MB. What its subclasses do with a
tag is theirs to bound. The first caller's measurements: platform/tests/agent/test_own_site.py."""

from html.parser import HTMLParser

TAGS_MAX = 60_000  # tags, comments and pieces of text read of one page
ATTRIBUTES_MAX = 400_000  # of all tags together
TAG_MAX = 200_000  # characters of one tag (a picture may stand in it); a longer one is passed over
TAG_MOST = 4000  # of most tags: what is looked at first


class Enough(Exception):
    """As much is read as one page may have. What was read stands."""


def _odd_quotes(tag: str) -> bool:
    return bool(tag.count('"') % 2 or tag.count("'") % 2)


class BoundedParser(HTMLParser):
    """A subclass calls `count` in each handler of its own; `feed` and `close` raise Enough at a
    limit, and `cut` says that the page had more."""

    def __init__(self, *, convert_charrefs: bool = True):
        super().__init__(convert_charrefs=convert_charrefs)
        self.cut = False
        self._tags = self._attributes = 0

    def count(self, attributes: int = 0) -> None:
        self._tags += 1
        self._attributes += attributes
        if self._tags > TAGS_MAX or self._attributes > ATTRIBUTES_MAX:
            self.cut = True
            raise Enough

    def handle_comment(self, data):
        self.count()

    handle_decl = handle_pi = unknown_decl = handle_comment

    # The parser's own pattern for a tag takes a hundred times the tag's size in memory, so it is
    # given only so much of the page. Both answer where the tag ends.

    def parse_starttag(self, i):
        whole = self.rawdata
        for most in (TAG_MOST, TAG_MAX):
            self.rawdata = whole[i : i + most]
            try:
                end = self.check_for_whole_start_tag(0)
                if end > 0 and most < TAG_MAX and _odd_quotes(self.rawdata[:end]):
                    continue  # that `>` may stand in a value that closes further on
                if end > 0:
                    return i + super().parse_starttag(0)
            finally:
                self.rawdata = whole
        return self._pass_over(i)

    def parse_endtag(self, i):
        whole = self.rawdata
        self.rawdata = whole[i : i + TAG_MOST]
        try:
            end = super().parse_endtag(0)
        finally:
            self.rawdata = whole
        return i + end if end >= 0 else self._pass_over(i)

    def _pass_over(self, i: int) -> int:
        """A tag too long to read, or one the page ends in."""
        self.count()
        after = self.rawdata.find(">", min(i + TAG_MAX, len(self.rawdata)))
        if after < 0:
            self.cut = len(self.rawdata) - i > TAG_MAX
            raise Enough
        return after + 1
