"""IANA projections, DST, and durable calendar settings."""
import unittest
from zoneinfo import ZoneInfo
from src.calendar_ui import project_event, preferences
import test_web

class CalendarProjectionTests(unittest.TestCase):
    def event(self, start, end, zone):
        return project_event({"title":"Test", "start":start,"end":end},ZoneInfo(zone),"calendar")

    def test_fractional_positive_offset_and_date_rollover(self):
        e=self.event("2026-12-01T20:00:00Z","2026-12-01T21:00:00Z","Asia/Kolkata")
        self.assertEqual(e['start_local'],'2026-12-02T01:30:00+05:30')
        self.assertEqual(e['start_offset_minutes'],330)
        self.assertEqual(e['start_utc'],'2026-12-01T20:00:00+00:00')

    def test_negative_offset_and_dst_follow_event_date(self):
        winter=self.event("2026-01-01T01:00:00Z","2026-01-01T02:00:00Z","America/New_York")
        summer=self.event("2026-07-01T01:00:00Z","2026-07-01T02:00:00Z","America/New_York")
        self.assertEqual(winter['start_local'],'2025-12-31T20:00:00-05:00')
        self.assertEqual(winter['start_offset_minutes'],-300)
        self.assertEqual(summer['start_offset_minutes'],-240)

    def test_dst_repeated_hour_keeps_distinct_utc_instants(self):
        e=self.event("2026-11-01T05:30:00Z","2026-11-01T06:30:00Z","America/New_York")
        self.assertEqual(e['start_local'],'2026-11-01T01:30:00-04:00')
        self.assertEqual(e['end_local'],'2026-11-01T01:30:00-05:00')

    def test_naive_time_rejected(self):
        with self.assertRaises(ValueError):
            self.event('2026-12-01T10:00:00','2026-12-01T11:00:00','UTC')

class CalendarApiTests(unittest.TestCase):
    def setUp(self):
        # Reuse the real graph fixture without inheriting its test methods.
        test_web.WebTests.setUp(self)

    def test_settings_validate_persist_and_require_csrf(self):
        data={'timezone':'America/New_York','week_start':'sunday','time_format':'12','afternoon_start':'12:30','afternoon_end':'16:30'}
        self.assertEqual(self.client.post('/api/settings',json=data).status_code,403)
        self.assertEqual(self.client.post('/api/settings',json=data,headers=self.headers).status_code,200)
        self.assertEqual(preferences(self.queue),data)
        for invalid in ({'timezone':'Mars/Test'},{'week_start':'friday'},{'afternoon_start':'25:00'},{'afternoon_end':'10:00'},{'time_format':'other'},{'timezone':None}):
            self.assertEqual(self.client.post('/api/settings',json=invalid,headers=self.headers).status_code,400)
        self.assertEqual(preferences(self.queue),data)

    def test_calendar_projects_snapshot_and_agent_bookings(self):
        from src.workflow_store import ActionStore
        from pathlib import Path
        Path(self.worker.calendar).write_text('{"events":[{"id":"existing-1","title":"Existing","start":"2026-12-01T10:00:00+05:30","end":"2026-12-01T11:00:00+05:30"}]}',encoding='utf-8')
        store=ActionStore(self.queue.root/'workflow'/'actions.sqlite')
        store.book_event('test',{'title':'Agent','start':'2026-12-01T12:00:00Z','end':'2026-12-01T13:00:00Z'},self.worker.calendar)
        self.client.post('/api/settings',json={'timezone':'UTC'},headers=self.headers)
        result=self.client.get('/api/calendar').json
        self.assertEqual([e['source'] for e in result['events']],['calendar','agent'])
        self.assertEqual(result['events'][0]['start_utc'],'2026-12-01T04:30:00+00:00')
        self.assertEqual(result['events'][0]['start_local'],result['events'][0]['start_utc'])

    def test_new_agent_run_uses_saved_policy(self):
        self.client.post('/api/settings',json={'timezone':'America/New_York','afternoon_start':'12:00','afternoon_end':'16:00'},headers=self.headers)
        key=test_web.WebTests.receive(self).json['id']
        self.worker.process_one()
        state=self.queue.message(key)['state']
        self.assertEqual(state['scheduling_policy'],{'afternoon_start':'12:00','afternoon_end':'16:00'})
        self.assertRegex(state['reference_time'],r'-0[45]:00$')
