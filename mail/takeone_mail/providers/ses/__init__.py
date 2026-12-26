"""Amazon SES (aws.amazon.com/ses), on its v2 HTTP API signed with AWS Signature Version 4:
provider.py; the signing, with the standard library alone: sigv4.py."""

from .provider import SES

PROVIDER = SES()
