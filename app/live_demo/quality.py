"""Read-only local evidence about simulation coverage, never a realism/accuracy score."""
from datetime import timedelta

from app.live_demo.config import Config, TZ, UTC, instant
from app.live_demo.store import connect, state


def quality_report(path, now, days=30):
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError('Choose 1–365 completed days')
    if now.tzinfo is None:
        raise ValueError('An aware observation time is required')
    now = now.astimezone(UTC)
    end = now.astimezone(TZ).date() - timedelta(days=1)
    start = end - timedelta(days=days-1)
    with connect(path) as db:
        db.execute('BEGIN')
        cfg = Config.model_validate(state(db, 'config'))
        imported_start, imported_end = state(db, 'imported_range')
        catalog = state(db, 'catalog')
        checkpoints = {row[0] for row in db.execute(
            'SELECT slot FROM demo_checkpoints WHERE slot>=? AND slot<? AND committed_at<=?',
            (instant(start, 0).isoformat(), instant(end+timedelta(days=1), 0).isoformat(), now.isoformat()))}
        sales = {row['business_date']: dict(row) for row in db.execute(
            "SELECT business_date,COUNT(*) records,SUM(quantity) units FROM demo_events WHERE kind='sale' AND synthetic=1 AND business_date BETWEEN ? AND ? AND received_at<=? GROUP BY business_date",
            (str(start), str(end), now.isoformat()))}
        event_counts = [dict(row) for row in db.execute(
            'SELECT source,kind,synthetic,COUNT(*) records FROM demo_events WHERE business_date BETWEEN ? AND ? AND received_at<=? GROUP BY source,kind,synthetic ORDER BY source,kind,synthetic',
            (str(start), str(end), now.isoformat()))]
        stock = [dict(row) for row in db.execute(
            "SELECT store_id,sku_id,MAX(CASE WHEN kind='opening' THEN 1 ELSE 0 END) has_opening FROM demo_events WHERE occurred_at<? AND received_at<=? GROUP BY store_id,sku_id",
            (instant(end+timedelta(days=1), 0).isoformat(), now.isoformat()))]
        next_slot, last_success = state(db, 'next_slot'), state(db, 'last_success')
    daily = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        copied = bool(imported_start and imported_start <= str(day) <= imported_end)
        applicable = cfg.start_date is not None and day >= cfg.start_date and not copied
        expected = [instant(day, hour).isoformat() for hour in range(10,20)] if applicable else []
        missing = [slot for slot in expected if slot not in checkpoints]
        status = ('copied_unverified' if copied else 'outside_simulation_window' if not applicable
                  else 'incomplete' if missing else 'complete')
        sale = sales.get(str(day), {})
        daily.append({'date': str(day), 'status': status, 'expected_slots': len(expected),
                      'committed_slots': len(expected)-len(missing), 'missing_slots': missing,
                      'recorded_sale_lines': sale.get('records', 0) if status == 'complete' else None,
                      'recorded_sale_units': sale.get('units', 0) if status == 'complete' else None})
    expected = sum(row['expected_slots'] for row in daily)
    committed = sum(row['committed_slots'] for row in daily)
    known_pairs = sum(row['has_opening'] for row in stock)
    missing_weights = sorted({item['category'] for item in catalog} - set(cfg.monthly))
    return {'version': 'simulation-quality-1', 'source': 'simulated_and_copied_unverified',
            'observed_at': now.isoformat(), 'start': str(start), 'through': str(end),
            'readiness': 'no_generated_window' if not expected else 'incomplete' if committed != expected else 'complete_simulation_window',
            'expected_slots': expected, 'committed_slots': committed,
            'slot_coverage_fraction': committed/expected if expected else None,
            'generated_catalog_pairs': len(catalog),
            'generated_stores': len({item['store'] for item in catalog}),
            'observed_store_sku_pairs': len(stock), 'pairs_with_opening_stock': known_pairs,
            'pairs_without_opening_stock': len(stock)-known_pairs,
            'categories_using_neutral_monthly_factors': missing_weights,
            'next_slot': next_slot, 'last_success': last_success, 'daily': daily,
            'event_counts': event_counts,
            'limitations': ['Completeness of simulation checkpoints is not realism, correctness of copied data, or independent ML accuracy.',
                           'Completed days end yesterday in Asia/Kolkata; today remains partial.',
                           'Missing, copied and out-of-window daily sales remain null; complete generated zero-sales days are zero.',
                           'Sale units are positive recorded sale quantities, not net returns, lost demand or customer identities.',
                           'Stock coverage counts observed store/SKU pairs with an opening movement, not all possible catalog combinations.',
                           'Absent category month weights use neutral factors; no festival effects or human labels are inferred.',
                           'Received/committed timestamps are bounded by observation time; this is not independent source verification.']}
