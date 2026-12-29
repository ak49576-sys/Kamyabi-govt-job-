"""Read-only quality audit of Kamyabi's authenticated admin vacancy records."""
import argparse
import json
import os
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from zoneinfo import ZoneInfo

from api_http import NoRedirect
from check_api import USER_AGENT

ADMIN_LIST = 'https://kamyabi.in/api/v1/admin/jobs'
PAGE_SIZE = 100
MAX_RECORDS = 5000


def fetch_status(status, key, opener=None):
    if not key or any(char in key for char in '\r\n'):
        raise ValueError('KAMYABI_ADMIN_API_KEY is required for the read-only admin audit')
    opener = opener or build_opener(NoRedirect)
    rows, offset, total_expected = [], 0, None
    while True:
        url = ADMIN_LIST + '?' + urlencode({'status': status, 'limit': PAGE_SIZE, 'offset': offset})
        request = Request(url, headers={
            'X-Api-Key': key, 'Accept': 'application/json', 'User-Agent': USER_AGENT,
            'Cache-Control': 'no-cache'})
        with opener.open(request, timeout=30) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', '').lower():
                raise ValueError(f'Admin {status} endpoint did not return JSON 200')
            payload = json.loads(response.read(2_000_001))
        if not isinstance(payload, dict) or not isinstance(payload.get('jobs'), list):
            raise ValueError(f'Unknown admin {status} response; audit stopped')
        page, total = payload['jobs'], payload.get('total')
        if type(total) is not int or total < 0 or not all(isinstance(row, dict) for row in page):
            raise ValueError(f'Malformed admin {status} pagination; audit stopped')
        if total_expected is None:
            total_expected = total
        elif total != total_expected:
            raise ValueError(f'Admin {status} total changed during pagination; audit stopped')
        rows.extend(page)
        if len(rows) > MAX_RECORDS:
            raise ValueError(f'Admin {status} inventory exceeds safety limit; audit stopped')
        if len(rows) >= total_expected:
            break
        if not page:
            raise ValueError(f'Incomplete admin {status} inventory; audit stopped')
        offset += len(page)
    if len(rows) != total_expected:
        raise ValueError(f'Admin {status} inventory count mismatch; audit stopped')
    return rows


def value(row, snake, camel=None):
    if snake in row:
        return row[snake]
    return row.get(camel) if camel else None


def is_rajasthan(row):
    text = ' '.join(str(row.get(k) or '') for k in
                    ('title', 'department', 'recruiting_body', 'state_or_central')).casefold()
    return any(token in text for token in (
        'rajasthan', 'rpsc', 'rssb', 'rsmssb', 'riico', 'rvunl', 'rvpn',
        'jvvnl', 'avvnl', 'jdvvnl', 'rajasthan police'))


def audit(approved, pending, today):
    issues = []
    ids = [value(row, 'job_id', 'jobId') for row in approved]
    duplicate_ids = {item for item, count in Counter(ids).items() if item and count > 1}
    notice_to_ids = defaultdict(set)
    active = expired = 0
    active_verified = 0
    rajasthan_active = rajasthan_expired = 0
    url_unverified = not_verified = 0

    for row in approved:
        job_id = value(row, 'job_id', 'jobId')
        notice = value(row, 'official_notification_url', 'officialNotificationUrl')
        if notice:
            notice_to_ids[notice].add(job_id)
        if not isinstance(job_id, str) or not job_id:
            issues.append({'job_id': None, 'issue': 'missing_job_id'})
        elif job_id in duplicate_ids:
            issues.append({'job_id': job_id, 'issue': 'duplicate_approved_job_id'})

        deadline = value(row, 'last_date', 'lastDate')
        try:
            if not isinstance(deadline, str):
                raise ValueError
            closing = date.fromisoformat(deadline[:10])
        except ValueError:
            issues.append({'job_id': job_id, 'issue': 'invalid_or_missing_deadline'})
            closing = None
        if closing:
            if closing < today:
                expired += 1
                issues.append({'job_id': job_id, 'issue': 'approved_deadline_expired',
                               'last_date': closing.isoformat()})
                if is_rajasthan(row):
                    rajasthan_expired += 1
            else:
                active += 1
                if is_rajasthan(row):
                    rajasthan_active += 1

        verified = value(row, 'verified')
        url_verified = value(row, 'url_verified', 'urlVerified')
        status = value(row, 'verification_status', 'verificationStatus')
        if verified is not True or status != 'approved':
            not_verified += 1
            issues.append({'job_id': job_id, 'issue': 'approved_record_not_fully_verified',
                           'verified': verified, 'verification_status': status})
        if url_verified is not True:
            url_unverified += 1
            issues.append({'job_id': job_id, 'issue': 'approved_record_url_not_verified'})
        if closing and closing >= today and verified is True and url_verified is True and status == 'approved':
            active_verified += 1

    for notice, job_ids in notice_to_ids.items():
        distinct = sorted(x for x in job_ids if x)
        if len(distinct) > 1:
            issues.append({'job_ids': distinct, 'issue': 'shared_official_notice_multiple_ids',
                           'official_notification_url': notice})

    return {
        'checked_date_ist': today.isoformat(),
        'approved_records': len(approved),
        'pending_records': len(pending),
        'approved_with_current_or_future_deadline': active,
        'approved_with_expired_deadline': expired,
        'approved_current_and_fully_verified': active_verified,
        'approved_not_fully_verified': not_verified,
        'approved_url_not_verified': url_unverified,
        'rajasthan_related_approved': {
            'current_or_future_deadline': rajasthan_active,
            'expired_deadline': rajasthan_expired,
        },
        'issues': issues,
        'issue_counts': dict(Counter(item['issue'] for item in issues)),
        'writes': 0,
        'note': 'Read-only admin audit. No records were changed, archived, approved or unpublished.',
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='output/job-quality/admin-job-audit.json')
    args = parser.parse_args()
    key = os.environ.get('KAMYABI_ADMIN_API_KEY', '')
    approved = fetch_status('approved', key)
    pending = fetch_status('pending', key)
    today = datetime.now(ZoneInfo('Asia/Kolkata')).date()
    report = audit(approved, pending, today)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != 'issues'}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
