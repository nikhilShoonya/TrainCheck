"use client";

/* The Induction Feedback Form (30 Nov 2026). Induction only: Training keeps its own FeedbackDialog unchanged.
   The same template for every induction; only the questions come from the induction's own form version.
   Order: rate every question, optional comments, the User Acknowledgement, then E-sign (type the full name, shown as
   a typed signature) and Submit. The server checks all of it again and stores the name and signing time. */

import { useId, useRef, useState, type FormEvent } from "react";
import { PenLine, Star } from "lucide-react";
import { FormError } from "@/components/ui";
import { Modal } from "@/components/ui/dialog";
import { ApiError, api } from "@/lib/api";
import { ACKNOWLEDGEMENT, cleanName, FORM_DESCRIPTION, MAX_SIGNATURE as MAX_NAME, missingStep, type InductionFormView } from "./inductionView";


const MAX_COMMENT = 2000;

interface Props<V> {
  view: InductionFormView;
  onClose: () => void;
  onSubmitted: (saved: V) => void;
  /** L&D's preview: everything works locally and nothing is sent. */
  preview?: boolean;
}

export function InductionFeedbackForm<V = unknown>({ view, onClose, onSubmitted, preview }: Props<V>) {
  const id = useId();
  const [ratings, setRatings] = useState<Record<string, number>>({});
  const [comment, setComment] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const [signing, setSigning] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false); // A second click while the first request runs sends nothing.
  const nameInput = useRef<HTMLInputElement>(null);
  const rated = view.questions.filter((q) => ratings[q.key]).length;
  const sections = [...new Set(view.questions.map((q) => q.section))];
  const signature = cleanName(name);

  /** Shows the signature step and puts the cursor in the name field. From E-sign the old message is cleared; from
      Submit the message saying why stays. */
  const openSignature = (clear = true) => {
    setSigning(true);
    if (clear) setError("");
    // The field appears with this render; focus it on the next frame.
    requestAnimationFrame(() => nameInput.current?.focus());
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (sending.current) return;
    const missing = missingStep({ questions: view.questions.length, rated, acknowledged, signing, name });
    if (missing) {
      setError(missing);
      if (missing.startsWith("Select E-sign")) openSignature(false);
      return;
    }
    if (preview) {
      onClose();
      return;
    }
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      // The induction this form belongs to: an employee can have several, each with its own feedback.
      const saved = await api.post<V>("/me/induction/feedback", { ...(view.assignment_id ? { assignment_id: view.assignment_id } : {}), ratings, comment: comment.trim() || null, acknowledged: true, signature_name: signature });
      onSubmitted(saved);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Your feedback could not be sent. Please try again.");
      setBusy(false);
      sending.current = false;
    }
  };

  return (
    <Modal title={preview ? "Induction Feedback Form (preview)" : "Induction Feedback Form"} onClose={() => !busy && onClose()} wide>
      <form className="feedback-form induction-feedback-form" onSubmit={(e) => void submit(e)} noValidate>
        <p className="induction-feedback-intro">{view.description ?? FORM_DESCRIPTION}</p>
        <div className="induction-feedback-meta">
          <span>
            Required <span className="required-mark" aria-hidden="true">*</span>
            <span className="sr-only"> fields are marked with an asterisk</span>
          </span>
          <strong>{view.induction_name}</strong>
        </div>
        {sections.map((section, sectionIndex) => (
          <section className="feedback-section" key={section} aria-labelledby={`${id}-section-${sectionIndex}`}>
            <h3 id={`${id}-section-${sectionIndex}`}>
              {sectionIndex + 1}. {section}
            </h3>
            <ol className="feedback-questions">
              {view.questions
                .filter((q) => q.section === section)
                .map((q) => (
                  <li key={q.key}>
                    <fieldset disabled={busy}>
                      <legend>
                        <span className="feedback-number">{view.questions.indexOf(q) + 1}</span>
                        <span>
                          {q.text} <span className="required-mark" aria-hidden="true">*</span>
                          <span className="sr-only"> (required)</span>
                        </span>
                      </legend>
                      <div className={`feedback-scale${q.stars ? " feedback-stars" : ""}`} role="radiogroup" aria-label={q.text} aria-required="true">
                        {q.options.map(({ value, label }) => (
                          <label key={value} className={ratings[q.key] === value ? "selected" : undefined}>
                            <input type="radio" name={`${id}-${q.key}`} value={value} aria-label={label} checked={ratings[q.key] === value} onChange={() => {
                                setRatings((r) => ({ ...r, [q.key]: value }));
                                setError("");
                              }} />
                            {q.stars ? (
                              <>
                                <Star aria-hidden="true" fill={(ratings[q.key] ?? 0) >= value ? "currentColor" : "none"} />
                                <span>{label}</span>
                              </>
                            ) : (
                              <span>{label}</span>
                            )}
                          </label>
                        ))}
                      </div>
                      {q.stars ? (
                        <div className="feedback-scale-labels" aria-hidden="true">
                          <span>{q.low_label}</span>
                          <span>{q.high_label}</span>
                        </div>
                      ) : null}
                    </fieldset>
                  </li>
                ))}
            </ol>
          </section>
        ))}
        {view.comment_enabled ? (
          <label className="field">
            {view.comment_label?.trim() || "Additional comments or suggestions"} (optional)
            <textarea name="comment" value={comment} disabled={busy} maxLength={MAX_COMMENT} onChange={(e) => setComment(e.target.value)} placeholder="Share any additional comments or suggestions." />
            <small>
              {comment.length} / {MAX_COMMENT}
            </small>
          </label>
        ) : null}

        <section className="induction-acknowledgement" aria-labelledby={`${id}-ack`}>
          <h3 id={`${id}-ack`}>User Acknowledgement</h3>
          <label className="checkline">
            <input type="checkbox" checked={acknowledged} disabled={busy} required aria-required="true" onChange={(e) => {
                setAcknowledged(e.target.checked);
                setError("");
              }} />
            <span>
              {view.acknowledgement ?? ACKNOWLEDGEMENT} <span className="required-mark" aria-hidden="true">*</span>
            </span>
          </label>
          {signing ? (
            <div className="induction-esign" id={`${id}-esign`}>
              <label className="field" htmlFor={`${id}-name`}>
                <span>
                  Full name <span className="required-mark" aria-hidden="true">*</span>
                </span>
                <input
                  ref={nameInput}
                  id={`${id}-name`}
                  name="signature_name"
                  type="text"
                  autoComplete="name"
                  required
                  aria-required="true"
                  maxLength={MAX_NAME}
                  disabled={busy}
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                    setError("");
                  }}
                  aria-describedby={`${id}-sig-help`}
                />
              </label>
              <span className="induction-signature-label" id={`${id}-sig-label`}>
                Signature preview
              </span>
              <div className={`induction-signature${signature ? "" : " empty"}`} role="img" aria-labelledby={`${id}-sig-label`} aria-label={signature ? `Signature preview: ${signature}` : "Signature preview: not signed yet"}>
                <span aria-hidden="true">{signature || "Your signature"}</span>
              </div>
              <small id={`${id}-sig-help`}>Your typed full name will appear as your e-signature.</small>
            </div>
          ) : null}
        </section>

        <FormError message={error} />
        <div className="dialog-actions induction-feedback-actions">
          <span className="small feedback-progress" aria-live="polite">
            {rated} of {view.questions.length} rated
          </span>
          <button type="button" className="btn secondary" disabled={busy} aria-expanded={signing} aria-controls={signing ? `${id}-esign` : undefined} onClick={() => openSignature()}>
            <PenLine aria-hidden="true" /> E-sign
          </button>
          <button type="submit" className="btn primary" disabled={busy}>
            {preview ? "Submit (preview)" : busy ? "Submitting…" : "Submit"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
