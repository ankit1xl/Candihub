/**
 * A toast that survives one full page load: left before the app reloads itself (starting or leaving the super
 * admin's company view swaps the whole account), shown once by the next page.
 */
const KEY = "candihub:notice";

export interface Notice {
  title: string;
  description?: string;
}

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;
const session = (): Store | undefined => (typeof sessionStorage === "undefined" ? undefined : sessionStorage);

export function leaveNotice(n: Notice, store: Store | undefined = session()): void {
  try {
    store?.setItem(KEY, JSON.stringify(n));
  } catch {
    // storage full or blocked: the page still changes, only without the toast
  }
}

/** The notice left for this page, if any; it is gone once read. */
export function takeNotice(store: Store | undefined = session()): Notice | null {
  try {
    const raw = store?.getItem(KEY);
    if (!raw) return null;
    store!.removeItem(KEY);
    const v: unknown = JSON.parse(raw);
    if (!v || typeof v !== "object" || typeof (v as Notice).title !== "string") return null;
    const { title, description } = v as Notice;
    return { title: title.slice(0, 200), ...(typeof description === "string" ? { description: description.slice(0, 400) } : {}) };
  } catch {
    return null;
  }
}
