"""Minimal previous-day planning changes, using existing history permissions."""
from datetime import timedelta
import json
from app.business.store import connect
from app.business.service import scoped
from app.live_demo.config import TZ, instant


def work_report(service, ctx, now):
    day = now.astimezone(TZ).date() - timedelta(days=1)
    result = {'date': str(day), 'status': 'unavailable', 'changes': [], 'total_changes': None,
              'note': 'Planning is not configured. No work completion is inferred.'}
    if ctx.role.value not in {'ADMIN','MANAGEMENT','STORE_MANAGER','HR_ADMIN','TEAM_LEAD'}:
        return result | {'status':'restricted', 'note':'Planning revision summaries require a planning lead or authorized manager. This does not indicate whether work was done.'}
    if service is None:
        return result
    low, high = instant(day,0).isoformat(), instant(day+timedelta(days=1),0).isoformat()
    changes = []
    with connect(service.path) as db:
        visible = {r['id']: r for r in scoped(db,ctx) if r['kind'] in {'task','project','milestone'}}
        # Join each recorded revision to its predecessor, not today's mutable status.
        rows = db.execute("""SELECT h.*, p.snapshot previous FROM business_history h
            LEFT JOIN business_history p ON p.id=h.id AND p.version=h.version-1
            WHERE h.at>=? AND h.at<? ORDER BY h.at,h.sequence""", (low, high))
        for row in rows:
            if row['id'] not in visible:
                continue
            snap = json.loads(row['snapshot'])
            prev = json.loads(row['previous']) if row['previous'] else None
            data = snap['data']
            changes.append({'id':snap['id'], 'kind':snap['kind'], 'store':snap['store_id'],
                            'source':snap['source'], 'version':snap['version'], 'at':row['at'],
                            'title':data.get('title',data.get('name','Untitled')),
                            'previous_status':prev['data'].get('status') if prev else None,
                            'status':data.get('status'), 'change':'created' if prev is None else 'updated'})
    # Limit response size without hiding that more revisions exist.
    return result | {'status':'available','changes':changes[:100], 'total_changes':len(changes),
                     'note':'Recorded revisions, not productivity or independently verified completion. Current access controls apply. Showing the first 100 changes; provenance is retained on every row.'}
