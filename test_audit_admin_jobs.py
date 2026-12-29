import json
import unittest
from datetime import date
from io import BytesIO
from audit_admin_jobs import audit, fetch_status


class FakeResponse:
    status = 200
    headers = {'Content-Type': 'application/json'}

    def __init__(self, payload):
        self.body = BytesIO(json.dumps(payload).encode())

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.body.read(size)


class FakeOpener:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.urls = []

    def open(self, request, timeout):
        self.urls.append(request.full_url)
        return FakeResponse(next(self.pages))


class AdminAuditTests(unittest.TestCase):
    def test_counts_expired_current_and_pending_without_writes(self):
        approved = [
            {'job_id': 'active', 'title': 'Central PSU opening', 'last_date': '2026-12-30',
             'verified': True, 'url_verified': True, 'verification_status': 'approved'},
            {'job_id': 'expired', 'title': 'Old opening', 'last_date': '2026-12-01',
             'verified': True, 'url_verified': False, 'verification_status': 'approved'},
        ]
        report = audit(approved, [{'job_id': 'pending'}], date(2026, 12, 29))
        self.assertEqual(report['approved_records'], 2)
        self.assertEqual(report['pending_records'], 1)
        self.assertEqual(report['approved_with_current_or_future_deadline'], 1)
        self.assertEqual(report['approved_with_expired_deadline'], 1)
        self.assertEqual(report['approved_current_and_fully_verified'], 1)
        self.assertEqual(report['approved_url_not_verified'], 1)
        self.assertEqual(report['writes'], 0)

    def test_detects_rajasthan_and_semantic_duplicate_notice(self):
        approved = [
            {'job_id': 'rpsc-one', 'title': 'RPSC recruitment', 'state_or_central': 'Rajasthan',
             'last_date': '2026-12-31', 'official_notification_url': 'https://rpsc.rajasthan.gov.in/a.pdf',
             'verified': True, 'url_verified': True, 'verification_status': 'approved'},
            {'job_id': 'rpsc-two', 'title': 'RPSC recruitment copy', 'state_or_central': 'Rajasthan',
             'last_date': '2026-12-31', 'official_notification_url': 'https://rpsc.rajasthan.gov.in/a.pdf',
             'verified': True, 'url_verified': True, 'verification_status': 'approved'},
        ]
        report = audit(approved, [], date(2026, 12, 29))
        self.assertEqual(report['rajasthan_related_approved']['current_or_future_deadline'], 2)
        self.assertEqual(report['issue_counts']['shared_official_notice_multiple_ids'], 1)

    def test_flags_approved_record_missing_verification(self):
        report = audit([{'job_id': 'bad', 'last_date': '2026-12-31'}], [], date(2026, 12, 29))
        self.assertEqual(report['approved_not_fully_verified'], 1)
        self.assertEqual(report['approved_url_not_verified'], 1)
        self.assertEqual(report['issue_counts']['approved_record_not_fully_verified'], 1)

    def test_fetch_status_reads_all_pages(self):
        opener = FakeOpener([
            {'total': 2, 'jobs': [{'job_id': 'one'}]},
            {'total': 2, 'jobs': [{'job_id': 'two'}]},
        ])
        rows = fetch_status('approved', 'secret', opener)
        self.assertEqual([row['job_id'] for row in rows], ['one', 'two'])
        self.assertIn('offset=1', opener.urls[1])

    def test_fetch_status_fails_closed_on_truncated_inventory(self):
        opener = FakeOpener([{'total': 2, 'jobs': [{'job_id': 'one'}]},
                             {'total': 2, 'jobs': []}])
        with self.assertRaises(ValueError):
            fetch_status('approved', 'secret', opener)

    def test_invalid_date_is_reported(self):
        report = audit([{'job_id': 'bad-date', 'last_date': 'not-a-date'}], [], date(2026, 12, 29))
        self.assertEqual(report['issue_counts']['invalid_or_missing_deadline'], 1)


if __name__ == '__main__':
    unittest.main()
