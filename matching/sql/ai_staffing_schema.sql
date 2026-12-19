--
-- PostgreSQL database dump
--

-- \restrict vnyPI0IIch15TfNb47Fr3d1Y5QYOQL0c0hAtmSCeThduzbc3WGKG76wgachL1Py

-- Dumped from database version 18.3
-- Dumped by pg_dump version 18.3

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: ai_staffing; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA ai_staffing;


--
-- Name: set_model_status(uuid, character varying, character varying, text); Type: FUNCTION; Schema: ai_staffing; Owner: -
--

CREATE FUNCTION ai_staffing.set_model_status(p_model_version_id uuid, p_new_status character varying, p_actor character varying, p_reason text DEFAULT NULL::text) RETURNS void
    LANGUAGE plpgsql
    SET search_path TO 'ai_staffing', 'public'
    AS $$
            DECLARE
                v_old_status VARCHAR(30);
                v_model_name VARCHAR(200);
            BEGIN
                IF p_new_status NOT IN ('draft','under_review','approved','active','archived','rejected') THEN
                    RAISE EXCEPTION 'Недопустимый статус модели: %', p_new_status;
                END IF;

                SELECT model_status, model_name
                  INTO v_old_status, v_model_name
                  FROM ai_staffing.model_versions
                 WHERE model_version_id = p_model_version_id
                 FOR UPDATE;

                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Модель % не найдена', p_model_version_id;
                END IF;

                IF p_new_status = 'active' THEN
                    -- Сначала архивируем прежнюю активную версию с тем же именем.
                    UPDATE ai_staffing.model_versions
                       SET model_status = 'archived',
                           archived_at = now()
                     WHERE model_name = v_model_name
                       AND model_status = 'active'
                       AND model_version_id <> p_model_version_id;

                    INSERT INTO ai_staffing.model_status_history
                        (model_version_id, old_status, new_status, changed_by, change_reason)
                    SELECT model_version_id, 'active', 'archived', p_actor,
                           'Автоматическая архивация при активации новой версии'
                      FROM ai_staffing.model_versions
                     WHERE model_name = v_model_name
                       AND model_status = 'archived'
                       AND model_version_id <> p_model_version_id
                       AND archived_at >= now() - interval '1 minute';
                END IF;

                UPDATE ai_staffing.model_versions
                   SET model_status = p_new_status,
                       approved_at = CASE WHEN p_new_status = 'approved' THEN now() ELSE approved_at END,
                       activated_at = CASE WHEN p_new_status = 'active' THEN now() ELSE activated_at END,
                       archived_at = CASE WHEN p_new_status = 'archived' THEN now() ELSE archived_at END
                 WHERE model_version_id = p_model_version_id;

                INSERT INTO ai_staffing.model_status_history
                    (model_version_id, old_status, new_status, changed_by, change_reason)
                VALUES
                    (p_model_version_id, v_old_status, p_new_status, p_actor, p_reason);
            END;
            $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: assignment_decisions; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.assignment_decisions (
    decision_id uuid DEFAULT gen_random_uuid() NOT NULL,
    recommendation_id uuid NOT NULL,
    task_id uuid NOT NULL,
    selected_candidate_id uuid,
    decision character varying(30) NOT NULL,
    decided_by character varying(200) NOT NULL,
    reason text,
    decided_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT assignment_decisions_decision_check CHECK (((decision)::text = ANY ((ARRAY['accepted_recommendation'::character varying, 'selected_other'::character varying, 'rejected_all'::character varying, 'no_assignment'::character varying, 'multiple_assignees'::character varying])::text[])))
);


--
-- Name: audit_log; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.audit_log (
    audit_id bigint NOT NULL,
    entity_type character varying(100) NOT NULL,
    entity_id character varying(200) NOT NULL,
    action character varying(100) NOT NULL,
    actor character varying(200),
    old_values jsonb,
    new_values jsonb,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: audit_log_audit_id_seq; Type: SEQUENCE; Schema: ai_staffing; Owner: -
--

ALTER TABLE ai_staffing.audit_log ALTER COLUMN audit_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ai_staffing.audit_log_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: candidate_feature_snapshots; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.candidate_feature_snapshots (
    candidate_snapshot_id uuid DEFAULT gen_random_uuid() NOT NULL,
    candidate_id uuid NOT NULL,
    captured_at timestamp with time zone DEFAULT now() NOT NULL,
    feature_values jsonb NOT NULL,
    criterion_k numeric(12,6),
    criterion_p numeric(12,6),
    criterion_t numeric(12,6),
    criterion_q numeric(12,6),
    criterion_a numeric(12,6),
    criterion_d numeric(12,6),
    feature_schema_version character varying(50)
);


--
-- Name: employee_absences; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.employee_absences (
    absence_id uuid DEFAULT gen_random_uuid() NOT NULL,
    employee_id uuid NOT NULL,
    absence_type character varying(50) NOT NULL,
    starts_at timestamp with time zone NOT NULL,
    ends_at timestamp with time zone NOT NULL,
    description text,
    CONSTRAINT employee_absences_check CHECK ((ends_at > starts_at))
);


--
-- Name: employee_profile_history; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.employee_profile_history (
    history_id bigint NOT NULL,
    employee_id uuid NOT NULL,
    captured_at timestamp with time zone DEFAULT now() NOT NULL,
    profile_data jsonb NOT NULL,
    change_reason text
);


--
-- Name: employee_profile_history_history_id_seq; Type: SEQUENCE; Schema: ai_staffing; Owner: -
--

ALTER TABLE ai_staffing.employee_profile_history ALTER COLUMN history_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ai_staffing.employee_profile_history_history_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: employee_skills; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.employee_skills (
    employee_skill_id uuid DEFAULT gen_random_uuid() NOT NULL,
    employee_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    proficiency_level smallint NOT NULL,
    experience_months integer,
    assessed_at timestamp with time zone,
    assessment_source character varying(100),
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    valid_from timestamp with time zone DEFAULT now() NOT NULL,
    valid_to timestamp with time zone,
    CONSTRAINT employee_skills_check CHECK (((valid_to IS NULL) OR (valid_to > valid_from))),
    CONSTRAINT employee_skills_experience_months_check CHECK (((experience_months IS NULL) OR (experience_months >= 0))),
    CONSTRAINT employee_skills_proficiency_level_check CHECK (((proficiency_level >= 1) AND (proficiency_level <= 5)))
);


--
-- Name: employee_workload; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.employee_workload (
    workload_id uuid DEFAULT gen_random_uuid() NOT NULL,
    employee_id uuid NOT NULL,
    task_id uuid,
    project_id uuid,
    workload_status character varying(30) DEFAULT 'planned'::character varying NOT NULL,
    planned_hours numeric(12,2),
    actual_hours numeric(12,2),
    allocation_percent numeric(5,2),
    starts_at timestamp with time zone,
    ends_at timestamp with time zone,
    source_system character varying(100),
    external_id character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT employee_workload_actual_hours_check CHECK (((actual_hours IS NULL) OR (actual_hours >= (0)::numeric))),
    CONSTRAINT employee_workload_allocation_percent_check CHECK (((allocation_percent IS NULL) OR ((allocation_percent >= (0)::numeric) AND (allocation_percent <= (100)::numeric)))),
    CONSTRAINT employee_workload_check CHECK (((ends_at IS NULL) OR (starts_at IS NULL) OR (ends_at >= starts_at))),
    CONSTRAINT employee_workload_planned_hours_check CHECK (((planned_hours IS NULL) OR (planned_hours >= (0)::numeric))),
    CONSTRAINT employee_workload_workload_status_check CHECK (((workload_status)::text = ANY ((ARRAY['planned'::character varying, 'in_progress'::character varying, 'completed'::character varying, 'cancelled'::character varying])::text[])))
);


--
-- Name: employees; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.employees (
    employee_id uuid DEFAULT gen_random_uuid() NOT NULL,
    external_id character varying(200),
    source_system character varying(100),
    full_name character varying(300) NOT NULL,
    email character varying(320),
    job_title character varying(200),
    specialization character varying(100),
    qualification character varying(50),
    employment_status character varying(30) DEFAULT 'active'::character varying NOT NULL,
    hire_date date,
    total_experience_months integer,
    profile_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT employees_employment_status_check CHECK (((employment_status)::text = ANY ((ARRAY['active'::character varying, 'inactive'::character varying, 'leave'::character varying, 'terminated'::character varying])::text[]))),
    CONSTRAINT employees_total_experience_months_check CHECK (((total_experience_months IS NULL) OR (total_experience_months >= 0)))
);


--
-- Name: knowledge_documents; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.knowledge_documents (
    document_id uuid DEFAULT gen_random_uuid() NOT NULL,
    project_id uuid,
    module_id uuid,
    document_title character varying(500) NOT NULL,
    document_type character varying(100),
    document_uri text,
    content_text text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    indexed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: model_coefficients; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_coefficients (
    coefficient_id uuid DEFAULT gen_random_uuid() NOT NULL,
    model_version_id uuid NOT NULL,
    criterion_code character varying(50) NOT NULL,
    coefficient_value numeric(20,10) NOT NULL,
    standard_error numeric(20,10),
    p_value numeric(12,10),
    confidence_low numeric(20,10),
    confidence_high numeric(20,10),
    is_intercept boolean DEFAULT false NOT NULL,
    constraint_info jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: model_comparisons; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_comparisons (
    comparison_id uuid DEFAULT gen_random_uuid() NOT NULL,
    candidate_version_id uuid NOT NULL,
    baseline_version_id uuid NOT NULL,
    comparison_result character varying(30) NOT NULL,
    metrics_diff jsonb DEFAULT '{}'::jsonb NOT NULL,
    segment_analysis jsonb DEFAULT '{}'::jsonb NOT NULL,
    stability_report jsonb DEFAULT '{}'::jsonb NOT NULL,
    practical_assessment text,
    evaluated_at timestamp with time zone DEFAULT now() NOT NULL,
    evaluated_by character varying(200),
    CONSTRAINT model_comparisons_check CHECK ((candidate_version_id <> baseline_version_id)),
    CONSTRAINT model_comparisons_comparison_result_check CHECK (((comparison_result)::text = ANY ((ARRAY['better'::character varying, 'equivalent'::character varying, 'worse'::character varying, 'inconclusive'::character varying])::text[])))
);


--
-- Name: model_metrics; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_metrics (
    metric_id uuid DEFAULT gen_random_uuid() NOT NULL,
    model_version_id uuid NOT NULL,
    metric_name character varying(100) NOT NULL,
    metric_value numeric(20,10) NOT NULL,
    dataset_type character varying(30) NOT NULL,
    segment jsonb DEFAULT '{}'::jsonb NOT NULL,
    measured_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT model_metrics_dataset_type_check CHECK (((dataset_type)::text = ANY ((ARRAY['train'::character varying, 'validation'::character varying, 'test'::character varying, 'time_holdout'::character varying, 'production'::character varying])::text[])))
);


--
-- Name: model_status_history; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_status_history (
    status_history_id bigint NOT NULL,
    model_version_id uuid NOT NULL,
    old_status character varying(30),
    new_status character varying(30) NOT NULL,
    changed_by character varying(200),
    change_reason text,
    changed_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: model_status_history_status_history_id_seq; Type: SEQUENCE; Schema: ai_staffing; Owner: -
--

ALTER TABLE ai_staffing.model_status_history ALTER COLUMN status_history_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ai_staffing.model_status_history_status_history_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: model_training_examples; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_training_examples (
    example_id uuid DEFAULT gen_random_uuid() NOT NULL,
    training_run_id uuid NOT NULL,
    execution_id uuid NOT NULL,
    assignment_id uuid,
    employee_id uuid NOT NULL,
    task_id uuid NOT NULL,
    feature_timestamp timestamp with time zone NOT NULL,
    features jsonb NOT NULL,
    targets jsonb NOT NULL,
    split_type character varying(20) NOT NULL,
    label_quality character varying(30) DEFAULT 'valid'::character varying NOT NULL,
    exclusion_reason text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT model_training_examples_label_quality_check CHECK (((label_quality)::text = ANY ((ARRAY['valid'::character varying, 'needs_review'::character varying, 'excluded'::character varying])::text[]))),
    CONSTRAINT model_training_examples_split_type_check CHECK (((split_type)::text = ANY ((ARRAY['train'::character varying, 'validation'::character varying, 'test'::character varying, 'time_holdout'::character varying])::text[])))
);


--
-- Name: model_training_runs; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_training_runs (
    training_run_id uuid DEFAULT gen_random_uuid() NOT NULL,
    run_status character varying(30) DEFAULT 'queued'::character varying NOT NULL,
    model_type character varying(30) DEFAULT 'statistical'::character varying NOT NULL,
    algorithm character varying(100) NOT NULL,
    training_started_at timestamp with time zone,
    training_finished_at timestamp with time zone,
    data_period_start timestamp with time zone,
    data_period_end timestamp with time zone,
    training_sample_size integer DEFAULT 0 NOT NULL,
    validation_sample_size integer DEFAULT 0 NOT NULL,
    feature_list jsonb DEFAULT '[]'::jsonb NOT NULL,
    hyperparameters jsonb DEFAULT '{}'::jsonb NOT NULL,
    preprocessing_config jsonb DEFAULT '{}'::jsonb NOT NULL,
    data_quality_report jsonb DEFAULT '{}'::jsonb NOT NULL,
    error_message text,
    created_by character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT model_training_runs_model_type_check CHECK (((model_type)::text = ANY ((ARRAY['expert'::character varying, 'statistical'::character varying, 'fallback'::character varying])::text[]))),
    CONSTRAINT model_training_runs_run_status_check CHECK (((run_status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'completed'::character varying, 'failed'::character varying, 'rejected'::character varying])::text[]))),
    CONSTRAINT model_training_runs_training_sample_size_check CHECK ((training_sample_size >= 0)),
    CONSTRAINT model_training_runs_validation_sample_size_check CHECK ((validation_sample_size >= 0))
);


--
-- Name: model_versions; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.model_versions (
    model_version_id uuid DEFAULT gen_random_uuid() NOT NULL,
    training_run_id uuid,
    version_label character varying(100) NOT NULL,
    model_name character varying(200) NOT NULL,
    model_type character varying(30) NOT NULL,
    algorithm character varying(100) NOT NULL,
    model_status character varying(30) DEFAULT 'draft'::character varying NOT NULL,
    trained_at timestamp with time zone,
    approved_at timestamp with time zone,
    activated_at timestamp with time zone,
    archived_at timestamp with time zone,
    training_data_period daterange,
    sample_size integer DEFAULT 0 NOT NULL,
    feature_schema jsonb DEFAULT '{}'::jsonb NOT NULL,
    hyperparameters jsonb DEFAULT '{}'::jsonb NOT NULL,
    preprocessing_config jsonb DEFAULT '{}'::jsonb NOT NULL,
    artifact_uri text,
    created_by character varying(200),
    approved_by character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    notes text,
    CONSTRAINT model_versions_model_status_check CHECK (((model_status)::text = ANY ((ARRAY['draft'::character varying, 'under_review'::character varying, 'approved'::character varying, 'active'::character varying, 'archived'::character varying, 'rejected'::character varying])::text[]))),
    CONSTRAINT model_versions_model_type_check CHECK (((model_type)::text = ANY ((ARRAY['expert'::character varying, 'statistical'::character varying, 'fallback'::character varying])::text[]))),
    CONSTRAINT model_versions_sample_size_check CHECK ((sample_size >= 0))
);


--
-- Name: project_modules; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.project_modules (
    module_id uuid DEFAULT gen_random_uuid() NOT NULL,
    project_id uuid NOT NULL,
    external_id character varying(200),
    module_name character varying(300) NOT NULL,
    description text,
    technologies jsonb DEFAULT '[]'::jsonb NOT NULL,
    architecture_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    required_skills jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: projects; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.projects (
    project_id uuid DEFAULT gen_random_uuid() NOT NULL,
    external_id character varying(200),
    source_system character varying(100),
    project_name character varying(300) NOT NULL,
    description text,
    domain character varying(200),
    architecture character varying(200),
    technology_stack jsonb DEFAULT '[]'::jsonb NOT NULL,
    constraints_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    project_status character varying(30) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT projects_project_status_check CHECK (((project_status)::text = ANY ((ARRAY['active'::character varying, 'paused'::character varying, 'completed'::character varying, 'archived'::character varying])::text[])))
);


--
-- Name: skills; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.skills (
    skill_id uuid DEFAULT gen_random_uuid() NOT NULL,
    skill_name character varying(200) NOT NULL,
    skill_category character varying(100) NOT NULL,
    description text,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: system_events; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.system_events (
    event_id bigint NOT NULL,
    event_type character varying(100) NOT NULL,
    severity character varying(20) DEFAULT 'info'::character varying NOT NULL,
    event_message text NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT system_events_severity_check CHECK (((severity)::text = ANY ((ARRAY['debug'::character varying, 'info'::character varying, 'warning'::character varying, 'error'::character varying, 'critical'::character varying])::text[])))
);


--
-- Name: system_events_event_id_seq; Type: SEQUENCE; Schema: ai_staffing; Owner: -
--

ALTER TABLE ai_staffing.system_events ALTER COLUMN event_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ai_staffing.system_events_event_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: task_assignment_snapshots; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_assignment_snapshots (
    snapshot_id uuid DEFAULT gen_random_uuid() NOT NULL,
    assignment_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    task_id uuid NOT NULL,
    captured_at timestamp with time zone DEFAULT now() NOT NULL,
    feature_values jsonb NOT NULL,
    criterion_k numeric(12,6),
    criterion_p numeric(12,6),
    criterion_t numeric(12,6),
    criterion_q numeric(12,6),
    criterion_a numeric(12,6),
    criterion_d numeric(12,6),
    project_context jsonb DEFAULT '{}'::jsonb NOT NULL,
    workload_context jsonb DEFAULT '{}'::jsonb NOT NULL,
    feature_schema_version character varying(50)
);


--
-- Name: task_assignments; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_assignments (
    assignment_id uuid DEFAULT gen_random_uuid() NOT NULL,
    task_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    recommendation_id uuid,
    candidate_id uuid,
    assigned_by character varying(200),
    assigned_at timestamp with time zone DEFAULT now() NOT NULL,
    assignment_role character varying(50) DEFAULT 'primary'::character varying NOT NULL,
    assignment_status character varying(30) DEFAULT 'active'::character varying NOT NULL,
    decision_reason text,
    unassigned_at timestamp with time zone,
    CONSTRAINT task_assignments_assignment_status_check CHECK (((assignment_status)::text = ANY ((ARRAY['active'::character varying, 'completed'::character varying, 'cancelled'::character varying, 'reassigned'::character varying])::text[])))
);


--
-- Name: task_candidates; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_candidates (
    candidate_id uuid DEFAULT gen_random_uuid() NOT NULL,
    recommendation_id uuid NOT NULL,
    task_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    rank_position integer,
    is_eligible boolean DEFAULT true NOT NULL,
    exclusion_reason text,
    score_total numeric(12,6),
    score_probability numeric(8,6),
    criterion_scores jsonb DEFAULT '{}'::jsonb NOT NULL,
    strengths jsonb DEFAULT '[]'::jsonb NOT NULL,
    risks jsonb DEFAULT '[]'::jsonb NOT NULL,
    explanation text,
    considered_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT task_candidates_rank_position_check CHECK (((rank_position IS NULL) OR (rank_position > 0))),
    CONSTRAINT task_candidates_score_probability_check CHECK (((score_probability IS NULL) OR ((score_probability >= (0)::numeric) AND (score_probability <= (1)::numeric))))
);


--
-- Name: task_executions; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_executions (
    execution_id uuid DEFAULT gen_random_uuid() NOT NULL,
    task_id uuid NOT NULL,
    assignment_id uuid,
    employee_id uuid NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    planned_effort_hours numeric(12,2),
    actual_effort_hours numeric(12,2),
    planned_due_at timestamp with time zone,
    actual_completed_at timestamp with time zone,
    execution_status character varying(30) DEFAULT 'in_progress'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT task_executions_actual_effort_hours_check CHECK (((actual_effort_hours IS NULL) OR (actual_effort_hours >= (0)::numeric))),
    CONSTRAINT task_executions_execution_status_check CHECK (((execution_status)::text = ANY ((ARRAY['in_progress'::character varying, 'completed'::character varying, 'cancelled'::character varying, 'blocked'::character varying])::text[]))),
    CONSTRAINT task_executions_planned_effort_hours_check CHECK (((planned_effort_hours IS NULL) OR (planned_effort_hours >= (0)::numeric)))
);


--
-- Name: task_outcomes; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_outcomes (
    outcome_id uuid DEFAULT gen_random_uuid() NOT NULL,
    execution_id uuid NOT NULL,
    accepted boolean,
    acceptance_score numeric(8,4),
    quality_score numeric(8,4),
    critical_defects integer DEFAULT 0 NOT NULL,
    total_defects integer DEFAULT 0 NOT NULL,
    rework_count integer DEFAULT 0 NOT NULL,
    code_review_score numeric(8,4),
    on_time boolean,
    delay_hours numeric(12,2),
    effort_deviation_pct numeric(10,4),
    requirements_changed boolean DEFAULT false NOT NULL,
    external_blocked boolean DEFAULT false NOT NULL,
    collaboration_context jsonb DEFAULT '{}'::jsonb NOT NULL,
    delay_reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    defect_reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    outcome_labels jsonb DEFAULT '{}'::jsonb NOT NULL,
    assessed_at timestamp with time zone DEFAULT now() NOT NULL,
    assessed_by character varying(200),
    data_quality_status character varying(30) DEFAULT 'pending'::character varying NOT NULL,
    notes text,
    CONSTRAINT task_outcomes_acceptance_score_check CHECK (((acceptance_score IS NULL) OR ((acceptance_score >= (0)::numeric) AND (acceptance_score <= (100)::numeric)))),
    CONSTRAINT task_outcomes_check CHECK ((total_defects >= critical_defects)),
    CONSTRAINT task_outcomes_code_review_score_check CHECK (((code_review_score IS NULL) OR ((code_review_score >= (0)::numeric) AND (code_review_score <= (100)::numeric)))),
    CONSTRAINT task_outcomes_critical_defects_check CHECK ((critical_defects >= 0)),
    CONSTRAINT task_outcomes_data_quality_status_check CHECK (((data_quality_status)::text = ANY ((ARRAY['pending'::character varying, 'valid'::character varying, 'needs_review'::character varying, 'rejected'::character varying])::text[]))),
    CONSTRAINT task_outcomes_quality_score_check CHECK (((quality_score IS NULL) OR ((quality_score >= (0)::numeric) AND (quality_score <= (100)::numeric)))),
    CONSTRAINT task_outcomes_rework_count_check CHECK ((rework_count >= 0)),
    CONSTRAINT task_outcomes_total_defects_check CHECK ((total_defects >= 0))
);


--
-- Name: task_recommendations; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_recommendations (
    recommendation_id uuid DEFAULT gen_random_uuid() NOT NULL,
    task_id uuid NOT NULL,
    model_version_id uuid,
    recommendation_status character varying(30) DEFAULT 'generated'::character varying NOT NULL,
    task_analysis jsonb DEFAULT '{}'::jsonb NOT NULL,
    model_type character varying(30) NOT NULL,
    model_version_label character varying(100),
    confidence numeric(5,4),
    generated_at timestamp with time zone DEFAULT now() NOT NULL,
    generated_by character varying(200),
    explanation text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT task_recommendations_confidence_check CHECK (((confidence IS NULL) OR ((confidence >= (0)::numeric) AND (confidence <= (1)::numeric)))),
    CONSTRAINT task_recommendations_model_type_check CHECK (((model_type)::text = ANY ((ARRAY['expert'::character varying, 'statistical'::character varying, 'fallback'::character varying])::text[]))),
    CONSTRAINT task_recommendations_recommendation_status_check CHECK (((recommendation_status)::text = ANY ((ARRAY['generated'::character varying, 'accepted'::character varying, 'rejected'::character varying, 'superseded'::character varying, 'error'::character varying])::text[])))
);


--
-- Name: task_required_skills; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.task_required_skills (
    task_required_skill_id uuid DEFAULT gen_random_uuid() NOT NULL,
    task_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    required_level smallint,
    importance numeric(6,4),
    is_mandatory boolean DEFAULT false NOT NULL,
    CONSTRAINT task_required_skills_importance_check CHECK (((importance IS NULL) OR ((importance >= (0)::numeric) AND (importance <= (1)::numeric)))),
    CONSTRAINT task_required_skills_required_level_check CHECK (((required_level IS NULL) OR ((required_level >= 1) AND (required_level <= 5))))
);


--
-- Name: tasks; Type: TABLE; Schema: ai_staffing; Owner: -
--

CREATE TABLE ai_staffing.tasks (
    task_id uuid DEFAULT gen_random_uuid() NOT NULL,
    external_id character varying(200),
    source_system character varying(100),
    project_id uuid NOT NULL,
    module_id uuid,
    title character varying(500) NOT NULL,
    description text,
    acceptance_criteria text,
    task_type character varying(100),
    complexity_level smallint,
    priority character varying(30),
    status character varying(40) DEFAULT 'new'::character varying NOT NULL,
    required_qualification character varying(50),
    planned_effort_hours numeric(12,2),
    planned_start_at timestamp with time zone,
    planned_due_at timestamp with time zone,
    actual_start_at timestamp with time zone,
    actual_completed_at timestamp with time zone,
    technical_requirements jsonb DEFAULT '{}'::jsonb NOT NULL,
    analyzed_requirements jsonb DEFAULT '{}'::jsonb NOT NULL,
    analysis_confidence numeric(5,4),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT tasks_analysis_confidence_check CHECK (((analysis_confidence IS NULL) OR ((analysis_confidence >= (0)::numeric) AND (analysis_confidence <= (1)::numeric)))),
    CONSTRAINT tasks_check CHECK (((planned_due_at IS NULL) OR (planned_start_at IS NULL) OR (planned_due_at >= planned_start_at))),
    CONSTRAINT tasks_complexity_level_check CHECK (((complexity_level IS NULL) OR ((complexity_level >= 1) AND (complexity_level <= 5)))),
    CONSTRAINT tasks_planned_effort_hours_check CHECK (((planned_effort_hours IS NULL) OR (planned_effort_hours >= (0)::numeric)))
);


--
-- Name: v_active_model; Type: VIEW; Schema: ai_staffing; Owner: -
--

CREATE VIEW ai_staffing.v_active_model AS
 SELECT model_version_id,
    model_name,
    version_label,
    model_type,
    algorithm,
    activated_at,
    sample_size
   FROM ai_staffing.model_versions mv
  WHERE ((model_status)::text = 'active'::text);


--
-- Name: v_employee_current_workload; Type: VIEW; Schema: ai_staffing; Owner: -
--

CREATE VIEW ai_staffing.v_employee_current_workload AS
 SELECT e.employee_id,
    e.full_name,
    count(ew.workload_id) FILTER (WHERE (((ew.workload_status)::text = ANY ((ARRAY['planned'::character varying, 'in_progress'::character varying])::text[])) AND ((ew.ends_at IS NULL) OR (ew.ends_at >= now())))) AS active_work_items,
    COALESCE(sum(ew.planned_hours) FILTER (WHERE (((ew.workload_status)::text = ANY ((ARRAY['planned'::character varying, 'in_progress'::character varying])::text[])) AND ((ew.ends_at IS NULL) OR (ew.ends_at >= now())))), (0)::numeric) AS planned_hours
   FROM (ai_staffing.employees e
     LEFT JOIN ai_staffing.employee_workload ew ON ((ew.employee_id = e.employee_id)))
  WHERE ((e.employment_status)::text = 'active'::text)
  GROUP BY e.employee_id, e.full_name;


--
-- Name: v_task_recommendation_candidates; Type: VIEW; Schema: ai_staffing; Owner: -
--

CREATE VIEW ai_staffing.v_task_recommendation_candidates AS
 SELECT tr.recommendation_id,
    tr.task_id,
    tr.generated_at,
    tr.model_type,
    tr.model_version_label,
    tc.candidate_id,
    tc.employee_id,
    e.full_name,
    tc.rank_position,
    tc.is_eligible,
    tc.score_total,
    tc.score_probability,
    tc.criterion_scores,
    tc.explanation
   FROM ((ai_staffing.task_recommendations tr
     JOIN ai_staffing.task_candidates tc ON ((tc.recommendation_id = tr.recommendation_id)))
     JOIN ai_staffing.employees e ON ((e.employee_id = tc.employee_id)));


--
-- Name: assignment_decisions assignment_decisions_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.assignment_decisions
    ADD CONSTRAINT assignment_decisions_pkey PRIMARY KEY (decision_id);


--
-- Name: audit_log audit_log_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.audit_log
    ADD CONSTRAINT audit_log_pkey PRIMARY KEY (audit_id);


--
-- Name: candidate_feature_snapshots candidate_feature_snapshots_candidate_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.candidate_feature_snapshots
    ADD CONSTRAINT candidate_feature_snapshots_candidate_id_key UNIQUE (candidate_id);


--
-- Name: candidate_feature_snapshots candidate_feature_snapshots_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.candidate_feature_snapshots
    ADD CONSTRAINT candidate_feature_snapshots_pkey PRIMARY KEY (candidate_snapshot_id);


--
-- Name: employee_absences employee_absences_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_absences
    ADD CONSTRAINT employee_absences_pkey PRIMARY KEY (absence_id);


--
-- Name: employee_profile_history employee_profile_history_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_profile_history
    ADD CONSTRAINT employee_profile_history_pkey PRIMARY KEY (history_id);


--
-- Name: employee_skills employee_skills_employee_id_skill_id_valid_from_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_skills
    ADD CONSTRAINT employee_skills_employee_id_skill_id_valid_from_key UNIQUE (employee_id, skill_id, valid_from);


--
-- Name: employee_skills employee_skills_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_skills
    ADD CONSTRAINT employee_skills_pkey PRIMARY KEY (employee_skill_id);


--
-- Name: employee_workload employee_workload_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_workload
    ADD CONSTRAINT employee_workload_pkey PRIMARY KEY (workload_id);


--
-- Name: employees employees_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employees
    ADD CONSTRAINT employees_pkey PRIMARY KEY (employee_id);


--
-- Name: employees employees_source_system_external_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employees
    ADD CONSTRAINT employees_source_system_external_id_key UNIQUE (source_system, external_id);


--
-- Name: knowledge_documents knowledge_documents_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.knowledge_documents
    ADD CONSTRAINT knowledge_documents_pkey PRIMARY KEY (document_id);


--
-- Name: model_coefficients model_coefficients_model_version_id_criterion_code_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_coefficients
    ADD CONSTRAINT model_coefficients_model_version_id_criterion_code_key UNIQUE (model_version_id, criterion_code);


--
-- Name: model_coefficients model_coefficients_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_coefficients
    ADD CONSTRAINT model_coefficients_pkey PRIMARY KEY (coefficient_id);


--
-- Name: model_comparisons model_comparisons_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_comparisons
    ADD CONSTRAINT model_comparisons_pkey PRIMARY KEY (comparison_id);


--
-- Name: model_metrics model_metrics_model_version_id_metric_name_dataset_type_seg_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_metrics
    ADD CONSTRAINT model_metrics_model_version_id_metric_name_dataset_type_seg_key UNIQUE (model_version_id, metric_name, dataset_type, segment);


--
-- Name: model_metrics model_metrics_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_metrics
    ADD CONSTRAINT model_metrics_pkey PRIMARY KEY (metric_id);


--
-- Name: model_status_history model_status_history_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_status_history
    ADD CONSTRAINT model_status_history_pkey PRIMARY KEY (status_history_id);


--
-- Name: model_training_examples model_training_examples_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_pkey PRIMARY KEY (example_id);


--
-- Name: model_training_examples model_training_examples_training_run_id_execution_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_training_run_id_execution_id_key UNIQUE (training_run_id, execution_id);


--
-- Name: model_training_runs model_training_runs_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_runs
    ADD CONSTRAINT model_training_runs_pkey PRIMARY KEY (training_run_id);


--
-- Name: model_versions model_versions_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_versions
    ADD CONSTRAINT model_versions_pkey PRIMARY KEY (model_version_id);


--
-- Name: model_versions model_versions_version_label_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_versions
    ADD CONSTRAINT model_versions_version_label_key UNIQUE (version_label);


--
-- Name: project_modules project_modules_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.project_modules
    ADD CONSTRAINT project_modules_pkey PRIMARY KEY (module_id);


--
-- Name: project_modules project_modules_project_id_external_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.project_modules
    ADD CONSTRAINT project_modules_project_id_external_id_key UNIQUE (project_id, external_id);


--
-- Name: projects projects_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.projects
    ADD CONSTRAINT projects_pkey PRIMARY KEY (project_id);


--
-- Name: projects projects_source_system_external_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.projects
    ADD CONSTRAINT projects_source_system_external_id_key UNIQUE (source_system, external_id);


--
-- Name: skills skills_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.skills
    ADD CONSTRAINT skills_pkey PRIMARY KEY (skill_id);


--
-- Name: skills skills_skill_name_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.skills
    ADD CONSTRAINT skills_skill_name_key UNIQUE (skill_name);


--
-- Name: system_events system_events_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.system_events
    ADD CONSTRAINT system_events_pkey PRIMARY KEY (event_id);


--
-- Name: task_assignment_snapshots task_assignment_snapshots_assignment_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignment_snapshots
    ADD CONSTRAINT task_assignment_snapshots_assignment_id_key UNIQUE (assignment_id);


--
-- Name: task_assignment_snapshots task_assignment_snapshots_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignment_snapshots
    ADD CONSTRAINT task_assignment_snapshots_pkey PRIMARY KEY (snapshot_id);


--
-- Name: task_assignments task_assignments_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignments
    ADD CONSTRAINT task_assignments_pkey PRIMARY KEY (assignment_id);


--
-- Name: task_candidates task_candidates_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_candidates
    ADD CONSTRAINT task_candidates_pkey PRIMARY KEY (candidate_id);


--
-- Name: task_candidates task_candidates_recommendation_id_employee_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_candidates
    ADD CONSTRAINT task_candidates_recommendation_id_employee_id_key UNIQUE (recommendation_id, employee_id);


--
-- Name: task_executions task_executions_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_executions
    ADD CONSTRAINT task_executions_pkey PRIMARY KEY (execution_id);


--
-- Name: task_outcomes task_outcomes_execution_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_outcomes
    ADD CONSTRAINT task_outcomes_execution_id_key UNIQUE (execution_id);


--
-- Name: task_outcomes task_outcomes_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_outcomes
    ADD CONSTRAINT task_outcomes_pkey PRIMARY KEY (outcome_id);


--
-- Name: task_recommendations task_recommendations_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_recommendations
    ADD CONSTRAINT task_recommendations_pkey PRIMARY KEY (recommendation_id);


--
-- Name: task_required_skills task_required_skills_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_required_skills
    ADD CONSTRAINT task_required_skills_pkey PRIMARY KEY (task_required_skill_id);


--
-- Name: task_required_skills task_required_skills_task_id_skill_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_required_skills
    ADD CONSTRAINT task_required_skills_task_id_skill_id_key UNIQUE (task_id, skill_id);


--
-- Name: tasks tasks_pkey; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.tasks
    ADD CONSTRAINT tasks_pkey PRIMARY KEY (task_id);


--
-- Name: tasks tasks_source_system_external_id_key; Type: CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.tasks
    ADD CONSTRAINT tasks_source_system_external_id_key UNIQUE (source_system, external_id);


--
-- Name: ix_absences_employee_period; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_absences_employee_period ON ai_staffing.employee_absences USING btree (employee_id, starts_at, ends_at);


--
-- Name: ix_assignments_employee; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_assignments_employee ON ai_staffing.task_assignments USING btree (employee_id, assigned_at DESC);


--
-- Name: ix_assignments_task; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_assignments_task ON ai_staffing.task_assignments USING btree (task_id, assigned_at DESC);


--
-- Name: ix_audit_entity; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_audit_entity ON ai_staffing.audit_log USING btree (entity_type, entity_id, occurred_at DESC);


--
-- Name: ix_candidates_employee; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_candidates_employee ON ai_staffing.task_candidates USING btree (employee_id);


--
-- Name: ix_candidates_recommendation_rank; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_candidates_recommendation_rank ON ai_staffing.task_candidates USING btree (recommendation_id, rank_position);


--
-- Name: ix_employee_skills_employee; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_employee_skills_employee ON ai_staffing.employee_skills USING btree (employee_id);


--
-- Name: ix_employee_skills_skill_level; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_employee_skills_skill_level ON ai_staffing.employee_skills USING btree (skill_id, proficiency_level);


--
-- Name: ix_executions_employee; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_executions_employee ON ai_staffing.task_executions USING btree (employee_id, completed_at DESC);


--
-- Name: ix_executions_task; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_executions_task ON ai_staffing.task_executions USING btree (task_id);


--
-- Name: ix_model_coefficients_version; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_model_coefficients_version ON ai_staffing.model_coefficients USING btree (model_version_id);


--
-- Name: ix_project_modules_project; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_project_modules_project ON ai_staffing.project_modules USING btree (project_id);


--
-- Name: ix_recommendations_task_date; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_recommendations_task_date ON ai_staffing.task_recommendations USING btree (task_id, generated_at DESC);


--
-- Name: ix_tasks_due; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_tasks_due ON ai_staffing.tasks USING btree (planned_due_at);


--
-- Name: ix_tasks_module; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_tasks_module ON ai_staffing.tasks USING btree (module_id);


--
-- Name: ix_tasks_project_status; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_tasks_project_status ON ai_staffing.tasks USING btree (project_id, status);


--
-- Name: ix_training_examples_run_split; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_training_examples_run_split ON ai_staffing.model_training_examples USING btree (training_run_id, split_type);


--
-- Name: ix_workload_employee_period; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_workload_employee_period ON ai_staffing.employee_workload USING btree (employee_id, starts_at, ends_at);


--
-- Name: ix_workload_task; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE INDEX ix_workload_task ON ai_staffing.employee_workload USING btree (task_id);


--
-- Name: ux_one_active_model_per_name; Type: INDEX; Schema: ai_staffing; Owner: -
--

CREATE UNIQUE INDEX ux_one_active_model_per_name ON ai_staffing.model_versions USING btree (model_name) WHERE ((model_status)::text = 'active'::text);


--
-- Name: assignment_decisions assignment_decisions_recommendation_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.assignment_decisions
    ADD CONSTRAINT assignment_decisions_recommendation_id_fkey FOREIGN KEY (recommendation_id) REFERENCES ai_staffing.task_recommendations(recommendation_id);


--
-- Name: assignment_decisions assignment_decisions_selected_candidate_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.assignment_decisions
    ADD CONSTRAINT assignment_decisions_selected_candidate_id_fkey FOREIGN KEY (selected_candidate_id) REFERENCES ai_staffing.task_candidates(candidate_id);


--
-- Name: assignment_decisions assignment_decisions_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.assignment_decisions
    ADD CONSTRAINT assignment_decisions_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id);


--
-- Name: candidate_feature_snapshots candidate_feature_snapshots_candidate_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.candidate_feature_snapshots
    ADD CONSTRAINT candidate_feature_snapshots_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES ai_staffing.task_candidates(candidate_id) ON DELETE CASCADE;


--
-- Name: employee_absences employee_absences_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_absences
    ADD CONSTRAINT employee_absences_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id) ON DELETE CASCADE;


--
-- Name: employee_profile_history employee_profile_history_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_profile_history
    ADD CONSTRAINT employee_profile_history_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id) ON DELETE CASCADE;


--
-- Name: employee_skills employee_skills_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_skills
    ADD CONSTRAINT employee_skills_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id) ON DELETE CASCADE;


--
-- Name: employee_skills employee_skills_skill_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_skills
    ADD CONSTRAINT employee_skills_skill_id_fkey FOREIGN KEY (skill_id) REFERENCES ai_staffing.skills(skill_id);


--
-- Name: employee_workload employee_workload_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_workload
    ADD CONSTRAINT employee_workload_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id) ON DELETE CASCADE;


--
-- Name: employee_workload employee_workload_project_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_workload
    ADD CONSTRAINT employee_workload_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai_staffing.projects(project_id) ON DELETE SET NULL;


--
-- Name: employee_workload employee_workload_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.employee_workload
    ADD CONSTRAINT employee_workload_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id) ON DELETE SET NULL;


--
-- Name: task_recommendations fk_recommendations_model_version; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_recommendations
    ADD CONSTRAINT fk_recommendations_model_version FOREIGN KEY (model_version_id) REFERENCES ai_staffing.model_versions(model_version_id) ON DELETE SET NULL;


--
-- Name: knowledge_documents knowledge_documents_module_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.knowledge_documents
    ADD CONSTRAINT knowledge_documents_module_id_fkey FOREIGN KEY (module_id) REFERENCES ai_staffing.project_modules(module_id) ON DELETE SET NULL;


--
-- Name: knowledge_documents knowledge_documents_project_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.knowledge_documents
    ADD CONSTRAINT knowledge_documents_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai_staffing.projects(project_id) ON DELETE CASCADE;


--
-- Name: model_coefficients model_coefficients_model_version_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_coefficients
    ADD CONSTRAINT model_coefficients_model_version_id_fkey FOREIGN KEY (model_version_id) REFERENCES ai_staffing.model_versions(model_version_id) ON DELETE CASCADE;


--
-- Name: model_comparisons model_comparisons_baseline_version_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_comparisons
    ADD CONSTRAINT model_comparisons_baseline_version_id_fkey FOREIGN KEY (baseline_version_id) REFERENCES ai_staffing.model_versions(model_version_id);


--
-- Name: model_comparisons model_comparisons_candidate_version_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_comparisons
    ADD CONSTRAINT model_comparisons_candidate_version_id_fkey FOREIGN KEY (candidate_version_id) REFERENCES ai_staffing.model_versions(model_version_id);


--
-- Name: model_metrics model_metrics_model_version_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_metrics
    ADD CONSTRAINT model_metrics_model_version_id_fkey FOREIGN KEY (model_version_id) REFERENCES ai_staffing.model_versions(model_version_id) ON DELETE CASCADE;


--
-- Name: model_status_history model_status_history_model_version_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_status_history
    ADD CONSTRAINT model_status_history_model_version_id_fkey FOREIGN KEY (model_version_id) REFERENCES ai_staffing.model_versions(model_version_id) ON DELETE CASCADE;


--
-- Name: model_training_examples model_training_examples_assignment_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES ai_staffing.task_assignments(assignment_id);


--
-- Name: model_training_examples model_training_examples_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id);


--
-- Name: model_training_examples model_training_examples_execution_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_execution_id_fkey FOREIGN KEY (execution_id) REFERENCES ai_staffing.task_executions(execution_id);


--
-- Name: model_training_examples model_training_examples_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id);


--
-- Name: model_training_examples model_training_examples_training_run_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_training_examples
    ADD CONSTRAINT model_training_examples_training_run_id_fkey FOREIGN KEY (training_run_id) REFERENCES ai_staffing.model_training_runs(training_run_id) ON DELETE CASCADE;


--
-- Name: model_versions model_versions_training_run_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.model_versions
    ADD CONSTRAINT model_versions_training_run_id_fkey FOREIGN KEY (training_run_id) REFERENCES ai_staffing.model_training_runs(training_run_id);


--
-- Name: project_modules project_modules_project_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.project_modules
    ADD CONSTRAINT project_modules_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai_staffing.projects(project_id) ON DELETE CASCADE;


--
-- Name: task_assignment_snapshots task_assignment_snapshots_assignment_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignment_snapshots
    ADD CONSTRAINT task_assignment_snapshots_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES ai_staffing.task_assignments(assignment_id) ON DELETE CASCADE;


--
-- Name: task_assignment_snapshots task_assignment_snapshots_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignment_snapshots
    ADD CONSTRAINT task_assignment_snapshots_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id);


--
-- Name: task_assignment_snapshots task_assignment_snapshots_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignment_snapshots
    ADD CONSTRAINT task_assignment_snapshots_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id);


--
-- Name: task_assignments task_assignments_candidate_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignments
    ADD CONSTRAINT task_assignments_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES ai_staffing.task_candidates(candidate_id);


--
-- Name: task_assignments task_assignments_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignments
    ADD CONSTRAINT task_assignments_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id);


--
-- Name: task_assignments task_assignments_recommendation_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignments
    ADD CONSTRAINT task_assignments_recommendation_id_fkey FOREIGN KEY (recommendation_id) REFERENCES ai_staffing.task_recommendations(recommendation_id);


--
-- Name: task_assignments task_assignments_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_assignments
    ADD CONSTRAINT task_assignments_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id);


--
-- Name: task_candidates task_candidates_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_candidates
    ADD CONSTRAINT task_candidates_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id);


--
-- Name: task_candidates task_candidates_recommendation_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_candidates
    ADD CONSTRAINT task_candidates_recommendation_id_fkey FOREIGN KEY (recommendation_id) REFERENCES ai_staffing.task_recommendations(recommendation_id) ON DELETE CASCADE;


--
-- Name: task_candidates task_candidates_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_candidates
    ADD CONSTRAINT task_candidates_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id) ON DELETE CASCADE;


--
-- Name: task_executions task_executions_assignment_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_executions
    ADD CONSTRAINT task_executions_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES ai_staffing.task_assignments(assignment_id);


--
-- Name: task_executions task_executions_employee_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_executions
    ADD CONSTRAINT task_executions_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES ai_staffing.employees(employee_id);


--
-- Name: task_executions task_executions_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_executions
    ADD CONSTRAINT task_executions_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id);


--
-- Name: task_outcomes task_outcomes_execution_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_outcomes
    ADD CONSTRAINT task_outcomes_execution_id_fkey FOREIGN KEY (execution_id) REFERENCES ai_staffing.task_executions(execution_id) ON DELETE CASCADE;


--
-- Name: task_recommendations task_recommendations_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_recommendations
    ADD CONSTRAINT task_recommendations_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id) ON DELETE CASCADE;


--
-- Name: task_required_skills task_required_skills_skill_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_required_skills
    ADD CONSTRAINT task_required_skills_skill_id_fkey FOREIGN KEY (skill_id) REFERENCES ai_staffing.skills(skill_id);


--
-- Name: task_required_skills task_required_skills_task_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.task_required_skills
    ADD CONSTRAINT task_required_skills_task_id_fkey FOREIGN KEY (task_id) REFERENCES ai_staffing.tasks(task_id) ON DELETE CASCADE;


--
-- Name: tasks tasks_module_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.tasks
    ADD CONSTRAINT tasks_module_id_fkey FOREIGN KEY (module_id) REFERENCES ai_staffing.project_modules(module_id);


--
-- Name: tasks tasks_project_id_fkey; Type: FK CONSTRAINT; Schema: ai_staffing; Owner: -
--

ALTER TABLE ONLY ai_staffing.tasks
    ADD CONSTRAINT tasks_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai_staffing.projects(project_id);


--
-- PostgreSQL database dump complete
--

-- \unrestrict vnyPI0IIch15TfNb47Fr3d1Y5QYOQL0c0hAtmSCeThduzbc3WGKG76wgachL1Py

