-- Keep the existing feedback_comment column for consumers.
ALTER TABLE medlog.medlog_run_state
    ADD COLUMN IF NOT EXISTS FeedbackValueState AggregateFunction(argMaxIf, String, DateTime64(9), UInt8);

ALTER TABLE medlog.mv_medlog_run_state MODIFY QUERY
SELECT
    RunId,
    minState(Timestamp) AS FirstSeenState,
    maxState(Timestamp) AS LastSeenState,
    countState() AS EventCountState,

    argMaxIfState(LogAttributes['medlog.model_instance.model_id'], Timestamp, LogAttributes['medlog.model_instance.model_id'] != '') AS ModelIdState,
    argMaxIfState(LogAttributes['medlog.model_instance.model_version'], Timestamp, LogAttributes['medlog.model_instance.model_version'] != '') AS ModelVersionState,
    argMaxIfState(LogAttributes['medlog.user_identity.caller_type'], Timestamp, LogAttributes['medlog.user_identity.caller_type'] != '') AS CallerTypeState,
    argMaxIfState(LogAttributes['medlog.user_identity.caller_id'], Timestamp, LogAttributes['medlog.user_identity.caller_id'] != '') AS CallerIdState,
    argMaxIfState(LogAttributes['medlog.target_identity.target_type'], Timestamp, LogAttributes['medlog.target_identity.target_type'] != '') AS TargetTypeState,
    argMaxIfState(LogAttributes['medlog.target_identity.target_id'], Timestamp, LogAttributes['medlog.target_identity.target_id'] != '') AS TargetIdState,
    argMaxIfState(LogAttributes['medlog.inputs.prompt'], Timestamp, LogAttributes['medlog.inputs.prompt'] != '') AS PromptState,
    argMaxIfState(LogAttributes['medlog.inputs.input_uri'], Timestamp, LogAttributes['medlog.inputs.input_uri'] != '') AS InputUriState,

    groupArrayIfState(LogAttributes['medlog.artifact.artifact_uri'], LogAttributes['medlog.artifact.artifact_uri'] != '') AS ArtifactUrisState,

    argMaxIfState(LogAttributes['medlog.output.output_type'], Timestamp, LogAttributes['medlog.output.output_type'] != '') AS OutputTypeState,
    argMaxIfState(LogAttributes['medlog.output.output_uri'], Timestamp, LogAttributes['medlog.output.output_uri'] != '') AS OutputUriState,

    argMaxIfState(LogAttributes['medlog.outcome.outcome_type'], Timestamp, LogAttributes['medlog.outcome.outcome_type'] != '') AS OutcomeTypeState,
    argMaxIfState(LogAttributes['medlog.outcome.occurred_at'], Timestamp, LogAttributes['medlog.outcome.occurred_at'] != '') AS OutcomeOccurredAtState,
    argMaxIfState(LogAttributes['medlog.outcome.evidence_uri'], Timestamp, LogAttributes['medlog.outcome.evidence_uri'] != '') AS OutcomeEvidenceUriState,

    argMaxIfState(LogAttributes['medlog.feedback.feedback_type'], Timestamp, LogAttributes['medlog.feedback.feedback_type'] != '') AS FeedbackTypeState,
    argMaxIfState(LogAttributes['medlog.feedback.rating_value'], Timestamp, LogAttributes['medlog.feedback.rating_value'] != '') AS FeedbackRatingState,
    argMaxIfState(LogAttributes['medlog.feedback.text'], Timestamp, LogAttributes['medlog.feedback.text'] != '') AS FeedbackCommentState,
    argMaxIfState(LogAttributes['medlog.feedback.value'], Timestamp, LogAttributes['medlog.feedback.value'] != '') AS FeedbackValueState
FROM medlog.medlog_events
WHERE RunId != ''
GROUP BY RunId;

CREATE OR REPLACE VIEW medlog.medlog_run_summary AS
SELECT
    RunId,
    minMerge(FirstSeenState) AS first_seen,
    maxMerge(LastSeenState) AS last_seen,
    countMerge(EventCountState) AS event_count,

    argMaxIfMerge(ModelIdState) AS model_id,
    argMaxIfMerge(ModelVersionState) AS model_version,
    argMaxIfMerge(CallerTypeState) AS caller_type,
    argMaxIfMerge(CallerIdState) AS caller_id,
    argMaxIfMerge(TargetTypeState) AS target_type,
    argMaxIfMerge(TargetIdState) AS target_id,
    argMaxIfMerge(PromptState) AS prompt,
    argMaxIfMerge(InputUriState) AS input_uri,

    groupArrayIfMerge(ArtifactUrisState) AS artifact_uris,

    argMaxIfMerge(OutputTypeState) AS output_type,
    argMaxIfMerge(OutputUriState) AS output_uri,

    argMaxIfMerge(OutcomeTypeState) AS outcome_type,
    argMaxIfMerge(OutcomeOccurredAtState) AS outcome_occurred_at,
    argMaxIfMerge(OutcomeEvidenceUriState) AS outcome_evidence_uri,

    argMaxIfMerge(FeedbackTypeState) AS feedback_type,
    toFloat64OrNull(argMaxIfMerge(FeedbackRatingState)) AS feedback_rating,
    argMaxIfMerge(FeedbackCommentState) AS feedback_comment,
    argMaxIfMerge(FeedbackValueState) AS feedback_value
FROM medlog.medlog_run_state
GROUP BY RunId;
