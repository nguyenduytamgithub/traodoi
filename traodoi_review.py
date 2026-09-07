"""One shared, read-only eligibility rule for automatic counterpart review."""


def review_pending(events, agent):
    if agent not in ('claude', 'codex'):
        return None
    executor = 'codex' if agent == 'claude' else 'claude'
    status, index = 'open', 0
    decision, decision_index = None, 0
    cancelled = False
    reports = []
    for event in events or ():
        kind = event.get('kind')
        if kind in ('message', 'decision'):
            index += 1
        if kind == 'decision' and event.get('from') == 'user':
            decision, decision_index = event, index
            cancelled, reports = False, []
        elif kind == 'meta_update' and 'status' in event:
            status = event['status']
            if status == 'closed':
                cancelled = True
        elif kind == 'report':
            reports.append(event)
    if (status != 'open' or cancelled or decision is None
            or decision.get('assignee') not in (executor, 'both')):
        return None
    reports = [report for report in reports
               if type(report.get('decision_index')) is int
               and report['decision_index'] == decision_index]
    # Any result by this reviewer consumes the offer, including execution results
    # on a both-assigned decision. A needs_user review is also the single result.
    if any(report.get('from') == agent for report in reports):
        return None
    completed = [report for report in reports if report.get('from') == executor
                 and report.get('status') == 'done'
                 and report.get('report_type', 'execution') == 'execution']
    if not completed:
        return None
    return {'decision_index': decision_index, 'executor': executor,
            'decision': decision, 'report': completed[-1]}
