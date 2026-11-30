"use client";

/* One induction's own configuration, shown as its Assessment and Feedback Form tabs (30 Nov 2026; it was one common
   configuration on the main Induction page before). Every batch of the induction uses it; other inductions, even in
   the same department, keep their own. Saving creates a new version; started assessments keep theirs. */

import { useState } from "react";
import { Icon } from "@/components/icons";
import { Btn, BtnLink, DataTable, Empty, Loaded, SelectField, TextField, useToast } from "@/components/ui";
import { DialogForm } from "@/features/admin/pages";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { InductionCard, InductionForm, InductionFormQuestion, InductionOverview, InductionSettings } from "@/lib/types";
import { ReadinessBadge } from "./InductionHome";
import { InductionFeedbackForm } from "./InductionFeedbackForm";
import { CONTROL_LABEL, inductionQuestionsHref, minutes, previewQuestions } from "./inductionView";

type Config = ReturnType<typeof useApi<InductionOverview>>;

export function useInductionConfiguration(id: string): Config {
  return useApi<InductionOverview>(`/admin/inductions/${id}/configuration`);
}

/** Shown above the tabs while this induction cannot be started, naming what is missing. */
export function ReadinessNotice({ config, onOpen }: { config: Config; onOpen: (tab: "assessment" | "feedback") => void }) {
  const r = config.data?.readiness;
  if (!r || r.ready) return null;
  return (
    <div className="notice left induction-readiness" role="status">
      <Icon name="alert" />
      <div>
        <strong>This induction is not ready yet.</strong> Its employees are not asked to take the assessment until its{" "}
        {!r.assessment.ready ? (
          <Btn kind="text" onClick={() => onOpen("assessment")}>
            Assessment
          </Btn>
        ) : null}
        {!r.assessment.ready && !r.feedback.ready ? " and " : null}
        {!r.feedback.ready ? (
          <Btn kind="text" onClick={() => onOpen("feedback")}>
            Feedback Form
          </Btn>
        ) : null}{" "}
        {!r.assessment.ready && !r.feedback.ready ? "are" : "is"} configured.
      </div>
    </div>
  );
}

/* ---------- Assessment ---------- */

export function AssessmentTab({ induction, config, onSaved }: { induction: InductionCard; config: Config; onSaved: () => void }) {
  const [rules, setRules] = useState(false);
  return (
    <Loaded state={config}>
      {(o) => (
        <>
          <section className="panel" aria-label={`${induction.name} assessment`}>
            <DataTable
              all
              headers={["Assessment", "Eligible questions", "Readiness", "Pass mark", "Duration", "Attempts", "Actions"]}
              rows={[
                [
                  <strong key="n">{induction.name} Assessment</strong>,
                  o.readiness.assessment.question_count,
                  <ReadinessBadge key="r" ready={o.readiness.assessment.ready} />,
                  o.settings ? `${o.settings.pass_mark_percent}%` : "Not set",
                  o.settings ? minutes(o.settings.duration_seconds) : "Not set",
                  "1",
                  <div className="row wrap" key="a">
                    <Btn onClick={() => setRules(true)}>Assessment Rules</Btn>
                    <BtnLink href={inductionQuestionsHref(induction.id)}>Manage Questions</BtnLink>
                  </div>,
                ],
              ]}
            />
          </section>
          <p className="small">
            Every batch of {induction.name} uses this assessment. Each employee takes it once, and gets every active question in the same order. Changes here do not affect other inductions.
            {o.settings ? ` Rules version ${o.settings.version}: ${o.settings.violation_limit} security violations submit automatically; full screen ${o.settings.require_fullscreen ? "required" : "not required"}.` : ""}
          </p>
          {o.readiness.assessment.problems.length ? (
            <div className="notice left" role="status">
              <strong>Needed before employees can start:</strong>
              <ul>
                {o.readiness.assessment.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {rules ? <RulesForm induction={induction} settings={o.settings} onClose={() => setRules(false)} onSaved={onSaved} /> : null}
        </>
      )}
    </Loaded>
  );
}

function RulesForm({ induction, settings, onClose, onSaved }: { induction: InductionCard; settings: InductionSettings | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  return (
    <DialogForm
      title={`${induction.name} assessment rules`}
      submitLabel="Save rules"
      onClose={onClose}
      onSubmit={async (form) => {
        await api.put(`/admin/inductions/${induction.id}/assessment/settings`, {
          duration_minutes: Number(form.get("duration_minutes")),
          pass_mark_percent: Number(form.get("pass_mark_percent")),
          violation_limit: Number(form.get("violation_limit")),
          require_fullscreen: form.has("require_fullscreen"),
        });
        toast("Rules saved as a new version. Attempts already started keep the rules they started with.");
        onSaved();
      }}
    >
      <p className="small">These rules apply to every batch of {induction.name} only. Enter the approved values; nothing is filled in for you.</p>
      <div className="form-grid">
        <TextField label="Duration (minutes) *" name="duration_minutes" type="number" min={1} max={600} required defaultValue={settings ? Math.round(settings.duration_seconds / 60) : ""} />
        <TextField label="Pass mark (%) *" name="pass_mark_percent" type="number" min={0} max={100} step="0.01" required defaultValue={settings?.pass_mark_percent ?? ""} />
        <TextField label="Security violations before automatic submission *" name="violation_limit" type="number" min={1} max={20} required defaultValue={settings?.violation_limit ?? ""} />
        <TextField label="Attempts" name="attempts" value="1 (fixed: each employee takes the induction assessment once)" readOnly disabled />
      </div>
      <label className="checkline">
        <input type="checkbox" name="require_fullscreen" defaultChecked={settings?.require_fullscreen ?? true} /> Require full-screen mode
      </label>
    </DialogForm>
  );
}

/* ---------- Feedback Form ---------- */

export function FeedbackFormTab({ induction, config, onSaved }: { induction: InductionCard; config: Config; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const [preview, setPreview] = useState<InductionForm | null>(null);
  return (
    <Loaded state={config}>
      {(o) => {
        const form = o.feedback_form;
        const sections = form ? [...new Set(form.questions.map((q) => q.section))] : [];
        return (
          <>
            <section className="panel" aria-labelledby="induction-form-title">
              <div className="row wrap between">
                <div>
                  <h2 id="induction-form-title">{induction.name} Feedback Form</h2>
                  <p className="small">
                    {form ? `Version ${form.version} · ${form.questions.length} rating question${form.questions.length === 1 ? "" : "s"} · comments ${form.comment_enabled ? "on" : "off"}.` : "No form yet."} Opens automatically after an employee submits the {induction.name} assessment.
                  </p>
                </div>
                <div className="row wrap">
                  <ReadinessBadge ready={o.readiness.feedback.ready} />
                  {form ? <Btn onClick={() => setPreview(form)}>Preview</Btn> : null}
                  <Btn kind="primary" onClick={() => setEditing(true)}>
                    {form ? "Edit form" : "Create form"}
                  </Btn>
                </div>
              </div>
              {form ? (
                sections.map((section, i) => (
                  <div key={section} className="induction-form-section">
                    <h3>
                      {i + 1}. {section}
                    </h3>
                    <ol>
                      {form.questions
                        .filter((q) => q.section === section)
                        .map((q) => (
                          <li key={q.key}>
                            {q.text} <small>({CONTROL_LABEL[q.control]})</small>
                          </li>
                        ))}
                    </ol>
                  </div>
                ))
              ) : (
                <Empty title={`${induction.name} has no feedback form yet.`} hint="Add the approved feedback questions for this induction. Training Feedback questions and other inductions' forms are not used here." />
              )}
              {form?.comment_enabled ? <p className="small">Comment box: {form.comment_label || "Additional comments or suggestions"} (optional).</p> : null}
            </section>
            <p className="small">
              Every induction uses the same form layout, with a User Acknowledgement and an e-signature before submission; only the questions differ. Saving creates a new version. Employees who already started their assessment keep the version they started with, and submitted answers keep their original wording.
            </p>
            {editing ? <FeedbackFormEditor induction={induction} form={form} onClose={() => setEditing(false)} onSaved={onSaved} /> : null}
            {preview ? (
              <InductionFeedbackForm
                preview
                view={{ induction_name: induction.name, questions: previewQuestions(preview.questions), comment_enabled: preview.comment_enabled, comment_label: preview.comment_label }}
                onClose={() => setPreview(null)}
                onSubmitted={() => setPreview(null)}
              />
            ) : null}
          </>
        );
      }}
    </Loaded>
  );
}

interface Draft {
  id: number;
  text: string;
  control: InductionFormQuestion["control"];
}

function FeedbackFormEditor({ induction, form, onClose, onSaved }: { induction: InductionCard; form: InductionForm | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [next, setNext] = useState(form?.questions.length ?? 1);
  const [rows, setRows] = useState<Draft[]>(() => (form?.questions.length ? form.questions.map((q, i) => ({ id: i, text: q.text, control: q.control })) : [{ id: 0, text: "", control: "SCALE" }]));
  const [commentEnabled, setCommentEnabled] = useState(form?.comment_enabled ?? true);
  const update = (id: number, patch: Partial<Draft>) => setRows((r) => r.map((x) => (x.id === id ? { ...x, ...patch } : x)));
  const move = (index: number, by: number) =>
    setRows((r) => {
      const copy = [...r];
      const [item] = copy.splice(index, 1);
      copy.splice(index + by, 0, item);
      return copy;
    });
  return (
    <DialogForm
      title={form ? `Edit ${induction.name} feedback form (version ${form.version})` : `Create ${induction.name} feedback form`}
      submitLabel="Save as new version"
      wide
      onClose={onClose}
      submitBlockedReason={!rows.length ? "Add at least one question." : null}
      onSubmit={async (data) => {
        await api.put(`/admin/inductions/${induction.id}/feedback-form`, {
          // No section: the server shows every question under "Induction Experience".
          questions: rows.map((r) => ({ text: r.text.trim(), control: r.control })),
          comment_enabled: commentEnabled,
          comment_label: commentEnabled ? String(data.get("comment_label") ?? "").trim() || null : null,
          expected_version: form?.version ?? 0,
        });
        toast(`${induction.name} feedback form saved as a new version.`);
        onSaved();
      }}
    >
      <p className="small">
        Enter the approved questions for {induction.name}. Each is rated with an existing control: 1–5 stars, or the Very Poor … Excellent scale. Employees answer every question, then confirm the acknowledgement and e-sign. Other inductions are not changed.
      </p>
      <ol className="induction-form-editor">
        {rows.map((r, i) => (
          <li key={r.id}>
            <fieldset>
              <legend>Question {i + 1}</legend>
              <TextField label="Question *" required minLength={3} maxLength={400} value={r.text} onChange={(e) => update(r.id, { text: e.target.value })} />
              <SelectField label="Rating control" value={r.control} onChange={(e) => update(r.id, { control: e.target.value as Draft["control"] })} options={(Object.keys(CONTROL_LABEL) as Draft["control"][]).map((value) => ({ value, label: CONTROL_LABEL[value] }))} />
              <div className="row wrap">
                <Btn kind="text" disabled={i === 0} onClick={() => move(i, -1)}>
                  Move up
                </Btn>
                <Btn kind="text" disabled={i === rows.length - 1} onClick={() => move(i, 1)}>
                  Move down
                </Btn>
                <Btn kind="text" tone="danger" disabled={rows.length === 1} onClick={() => setRows((x) => x.filter((y) => y.id !== r.id))}>
                  Remove
                </Btn>
              </div>
            </fieldset>
          </li>
        ))}
      </ol>
      <Btn
        onClick={() => {
          setRows((r) => [...r, { id: next, text: "", control: "SCALE" }]);
          setNext((n) => n + 1);
        }}
        disabled={rows.length >= 30}
      >
        <Icon name="plus" /> Add question
      </Btn>
      <label className="checkline">
        <input type="checkbox" checked={commentEnabled} onChange={(e) => setCommentEnabled(e.target.checked)} /> Offer an optional comment box
      </label>
      {commentEnabled ? <TextField label="Comment box label" name="comment_label" maxLength={300} defaultValue={form?.comment_label ?? ""} placeholder="Additional comments or suggestions" /> : null}
    </DialogForm>
  );
}
