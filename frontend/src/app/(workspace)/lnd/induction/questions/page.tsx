import { redirect } from "next/navigation";

/* The common question paper was replaced by each induction's own paper (30 Nov 2026): choose an induction, then its
   Assessment tab. Old links land on the Induction list instead of a missing page. */
export default function Page() {
  redirect("/lnd/induction");
}
