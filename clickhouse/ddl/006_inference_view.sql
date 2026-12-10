CREATE VIEW IF NOT EXISTS medlog.medlog_inference_view AS
WITH RECURSIVE ancestors AS
(
    SELECT
        RunId, EventId, ParentEventId, EventType,
        if(EventType = 'outcome', LogAttributes['medlog.outcome.outcome_type'],
            LogAttributes['medlog.feedback.feedback_type']) AS kind,
        [EventId] AS path
    FROM medlog.medlog_events
    WHERE EventType IN ('outcome', 'user-feedback') AND RunId != '' AND ParentEventId != ''

    UNION ALL

    SELECT
        a.RunId, a.EventId, e.ParentEventId, a.EventType, a.kind,
        arrayPushBack(a.path, e.EventId)
    FROM ancestors AS a
    INNER JOIN medlog.medlog_events AS e ON a.RunId = e.RunId AND a.ParentEventId = e.EventId
    WHERE e.EventType != 'inference-start' AND e.ParentEventId != '' AND NOT has(a.path, e.EventId)
),
observations AS
(
    SELECT
        a.RunId AS RunId,
        e.EventId AS InferenceEventId,
        arraySort(groupUniqArrayIf((a.EventId, a.kind), a.EventType = 'outcome')) AS outcomes,
        arraySort(groupUniqArrayIf((a.EventId, a.kind), a.EventType = 'user-feedback')) AS feedback
    FROM ancestors AS a
    INNER JOIN medlog.medlog_events AS e ON a.RunId = e.RunId AND a.ParentEventId = e.EventId
    WHERE e.EventType = 'inference-start'
    GROUP BY a.RunId, e.EventId
),
inferences AS
(
    SELECT RunId, EventId AS InferenceEventId
    FROM medlog.medlog_events
    WHERE EventType = 'inference-start'
    GROUP BY RunId, EventId
)
SELECT i.RunId, i.InferenceEventId, o.outcomes, o.feedback
FROM inferences AS i
LEFT JOIN observations AS o ON i.RunId = o.RunId AND i.InferenceEventId = o.InferenceEventId;
