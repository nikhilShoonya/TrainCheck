"use client";

/* The main Induction page (L&D Admin): induction cards and Create Induction. Each induction's own Assessment,
   Feedback Form and Records live inside it (30 Nov 2026: there is no common configuration any more). */

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Icon } from "@/components/icons";
import { Badge, Btn, BtnLink, Empty, Field, Loaded, Loading, PageTitle, SelectField, TextField, useToast } from "@/components/ui";
import { DialogForm } from "@/features/admin/pages";
import { Glyph } from "@/features/dashboard/widgets";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { InductionCard, OrgUnit, Named } from "@/lib/types";
import { inductionDetailHref, inductionHref } from "./inductionView";

export const INDUCTION_EYEBROW = "L&D ADMIN";

/** Tabs drawn with the existing filled (current) and outlined buttons, as in the reference screens. */
export function Tabs<T extends string>({ tabs, current, onChange, label, small }: { tabs: [T, string][]; current: T; onChange: (tab: T) => void; label: string; small?: boolean }) {
  return (
    <div className={`row wrap induction-tabs${small ? " induction-subtabs" : ""}`} role="tablist" aria-label={label}>
      {tabs.map(([value, text]) => (
        <Btn
          key={value}
          kind={value === current ? "primary" : "secondary"}
          role="tab"
          aria-selected={value === current}
          tabIndex={value === current ? 0 : -1}
          onClick={() => onChange(value)}
          onKeyDown={(e) => {
            // Arrow keys move between tabs, as for any tab list.
            if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
            const index = tabs.findIndex(([v]) => v === current);
            const next = tabs[(index + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length][0];
            onChange(next);
            const buttons = e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>("[role=tab]");
            buttons?.[tabs.findIndex(([v]) => v === next)]?.focus();
          }}
        >
          {text}
        </Btn>
      ))}
    </div>
  );
}

export function ReadinessBadge({ ready }: { ready: boolean }) {
  return <span className={`badge ${ready ? "success" : "warning"}`}>{ready ? "Ready" : "Not ready"}</span>;
}

export function InductionHome() {
  return (
    <Suspense fallback={<Loading />}>
      <InductionHomeInner />
    </Suspense>
  );
}

function InductionHomeInner() {
  const params = useSearchParams();
  const router = useRouter();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const [creating, setCreating] = useState(false);
  return (
    <>
      <PageTitle
        eyebrow={INDUCTION_EYEBROW}
        title="Induction"
        description="Manage new-joiner induction programmes, batches and records. Each induction has its own assessment and feedback form, and each employee completes them only once."
        action={
          <Btn kind="primary" onClick={() => setCreating(true)}>
            <Icon name="plus" /> Create Induction
          </Btn>
        }
      />
      <InductionCards
        search={search}
        onSearch={(value) => {
          setSearch(value);
          window.history.replaceState(window.history.state, "", inductionHref(value));
        }}
      />
      {creating ? <InductionForm induction={null} onClose={() => setCreating(false)} onSaved={(id) => router.push(inductionDetailHref(id, "assessment", { cards: search }))} /> : null}
    </>
  );
}

/* ---------- Induction cards ---------- */

function InductionCards({ search, onSearch }: { search: string; onSearch: (value: string) => void }) {
  const state = useApi<InductionCard[]>("/admin/inductions");
  return (
    <>
      <form className="filters" role="search" aria-label="Inductions" onSubmit={(e) => e.preventDefault()}>
        <TextField label="Search inductions" name="q" type="search" placeholder="Induction name" autoComplete="off" value={search} onChange={(e) => onSearch(e.target.value)} />
      </form>
      <Loaded state={state}>
        {(all) => {
          // Create Induction stays in the page heading only, so the empty list does not repeat it.
          if (!all.length) return <Empty title="No inductions yet." hint="Use Create Induction above to add one for a department, then add batches and employees to it." />;
          const term = search.trim().toLowerCase();
          const shown = term ? all.filter((i) => `${i.name} ${i.category ?? ""} ${i.department.name}`.toLowerCase().includes(term)) : all;
          return (
            <>
              <p className="small" role="status" aria-live="polite">
                {term ? `${shown.length} of ${all.length} inductions match.` : `${all.length} induction${all.length === 1 ? "" : "s"}.`}
              </p>
              {shown.length ? (
                <section className="course-grid personal-courses completion-cards" aria-label="Inductions">
                  {shown.map((i, n) => {
                    const c = i.counts ?? { assigned: 0, completed: 0, pending: 0, batches: 0, members: 0, assessment_submitted: 0 };
                    return (
                      <article className="panel course-card completion-card training-card" key={i.id} aria-labelledby={`induction-${i.id}`}>
                        <div className="training-card-head">
                          <Glyph index={n} icon={n % 2 ? "headphones" : "shield"} />
                          <div className="training-card-title">
                            <span className="row wrap induction-card-badges">
                              <Badge status={i.status} />
                              {i.configuration_ready === false ? <span className="badge warning">Setup needed</span> : null}
                            </span>
                            <h2 id={`induction-${i.id}`}>{i.name}</h2>
                            <p>{i.description || "No description."}</p>
                          </div>
                        </div>
                        <h3 className="completion-counts-title">Induction</h3>
                        <dl className="completion-counts">
                          <div>
                            <dt>Employees assigned</dt>
                            <dd>{c.assigned}</dd>
                          </div>
                          <div className="recorded">
                            <dt>Completed induction</dt>
                            <dd>{c.completed}</dd>
                          </div>
                          <div>
                            <dt>Pending</dt>
                            <dd>{c.pending}</dd>
                          </div>
                        </dl>
                        {c.assigned ? (
                          <div className="training-card-progress">
                            <span>
                              {c.completed} of {c.assigned} completed
                            </span>
                            <progress max={c.assigned} value={c.completed} aria-label={`${c.completed} of ${c.assigned} employees completed`} />
                          </div>
                        ) : null}
                        <small className="completion-note">
                          {i.department.name} department · {c.batches} batch{c.batches === 1 ? "" : "es"}.{i.configuration_ready === false ? " Configure its Assessment and Feedback Form before employees can start." : " Assessment and feedback are recorded once per employee."}
                        </small>
                        <div className="row wrap training-card-foot">
                          <BtnLink href={inductionDetailHref(i.id, "batches", { cards: search })} kind="primary">
                            View Employees<span className="sr-only"> for {i.name}</span> <Icon name="arrow" />
                          </BtnLink>
                        </div>
                      </article>
                    );
                  })}
                </section>
              ) : (
                <>
                  <Empty title={`No induction name matches “${search.trim()}”.`} hint="Check the spelling, or clear the search to see every induction." />
                  <div className="row">
                    <Btn onClick={() => onSearch("")}>Clear search</Btn>
                  </div>
                </>
              )}
            </>
          );
        }}
      </Loaded>
    </>
  );
}

/** Create or edit an induction card. Its department decides who can be assigned; it cannot change once anyone joined. */
export function InductionForm({ induction, onClose, onSaved }: { induction: InductionCard | null; onClose: () => void; onSaved: (id: string) => void }) {
  const departments = useApi<OrgUnit[]>("/admin/departments");
  const trainers = useApi<(Named & { is_active?: boolean })[]>("/admin/trainers");
  const toast = useToast();
  const active = (departments.data ?? []).filter((d) => d.is_active || d.id === induction?.department.id);
  const [status, setStatus] = useState(false);
  return (
    <DialogForm
      title={induction ? "Edit induction" : "Create induction"}
      submitLabel={induction ? "Save changes" : "Create induction"}
      onClose={onClose}
      submitBlockedReason={departments.error ? `Departments could not be loaded. ${departments.error.message}` : !departments.data ? "Loading departments…" : !active.length ? "No active department exists. Add one in Departments & Functions first." : null}
      extraAction={
        induction ? (
          <Btn
            tone={induction.status === "ACTIVE" ? "danger" : "success"}
            disabled={status}
            onClick={async () => {
              setStatus(true);
              try {
                await api.post(`/admin/inductions/${induction.id}/status`, { status: induction.status === "ACTIVE" ? "ARCHIVED" : "ACTIVE" });
                toast(induction.status === "ACTIVE" ? `${induction.name} archived. Its records are kept.` : `${induction.name} reactivated.`);
                onSaved(induction.id);
                onClose();
              } catch (e) {
                toast((e as Error).message);
                setStatus(false);
              }
            }}
          >
            {induction.status === "ACTIVE" ? "Archive" : "Reactivate"}
          </Btn>
        ) : null
      }
      onSubmit={async (form) => {
        const body = {
          name: form.get("name"),
          category: form.get("category") || null,
          description: form.get("description") || null,
          department_id: form.get("department_id"),
          trainer_id: form.get("trainer_id") || null,
        };
        const saved = induction ? await api.patch<InductionCard>(`/admin/inductions/${induction.id}`, body) : await api.post<InductionCard>("/admin/inductions", body);
        toast(induction ? "Induction saved." : `${saved.name} created. Set up its assessment and feedback form, then add a batch.`);
        onSaved(saved.id);
      }}
    >
      <TextField label="Induction code" name="code" value={induction?.induction_code ?? "Generated automatically when saved"} readOnly disabled />
      <TextField label="Induction name *" name="name" required minLength={2} maxLength={200} defaultValue={induction?.name} placeholder="For example IT Induction" />
      <TextField label="Category / topic" name="category" maxLength={120} defaultValue={induction?.category ?? ""} />
      <Field label="Description">
        <textarea name="description" maxLength={4000} defaultValue={induction?.description ?? ""} />
      </Field>
      <SelectField
        label="Department *"
        name="department_id"
        required
        defaultValue={induction?.department.id}
        placeholder={departments.data ? "Choose the department this induction is for" : "Loading departments…"}
        options={active.map((d) => ({ value: d.id, label: `${d.name} (${d.code})` }))}
      />
      <p className="small">Only active employees of this department can be added to its batches and assigned.</p>
      <SelectField label="Trainer" name="trainer_id" placeholder="None" defaultValue={induction?.trainer?.id ?? ""} options={(trainers.data ?? []).filter((t) => t.is_active !== false || t.id === induction?.trainer?.id).map((t) => ({ value: t.id, label: t.name }))} />
    </DialogForm>
  );
}
