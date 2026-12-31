// Small stroke icons, drawn for this app (24px grid, 1.6 stroke).
const P = { fill: "none", stroke: "currentColor", strokeWidth: 1.6, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
export const Icon = {
  mark: () => (
    <svg viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="3" width="26" height="26" rx="9" fill="#C9F065" />
      <path d="M7 17h4.5l2-5 3.2 9 2.3-6H25" fill="none" stroke="#121314" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
  ),
  overview: () => <svg viewBox="0 0 24 24" {...P}><path d="M4 18c2.5-6 4.5-6 6.5-2s4-8 6.5-9 3 2 3 2" /><path d="M4 21h16" /></svg>,
  devices: () => <svg viewBox="0 0 24 24" {...P}><rect x="6" y="6" width="12" height="12" rx="4" /><path d="M9 6V3h6v3M9 18v3h6v-3" /></svg>,
  consent: () => <svg viewBox="0 0 24 24" {...P}><path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z" /><path d="M9 12l2 2 4-4" /></svg>,
  sync: () => <svg viewBox="0 0 24 24" {...P}><path d="M4 12a8 8 0 0 1 13.7-5.6L20 8.5M20 4v4.5h-4.5" /><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15.5M4 20v-4.5h4.5" /></svg>,
  outbox: () => <svg viewBox="0 0 24 24" {...P}><path d="M4 13l2-8h12l2 8v6H4z" /><path d="M4 13h5l1 2h4l1-2h5" /></svg>,
  assistant: () => <svg viewBox="0 0 24 24" {...P}><path d="M5 5h14v10H10l-4 4v-4H5z" /><path d="M9 10h.01M12 10h.01M15 10h.01" /></svg>,
  connect: () => <svg viewBox="0 0 24 24" {...P}><path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0z" /><path d="M12 16v4" /></svg>,
  intel: () => <svg viewBox="0 0 24 24" {...P}><circle cx="5" cy="6" r="2" /><circle cx="5" cy="18" r="2" /><circle cx="12" cy="12" r="2.2" /><circle cx="19" cy="7" r="2" /><circle cx="19" cy="17" r="2" /><path d="M7 7l3.2 3.6M7 17l3.2-3.6M14 11l3.2-2.8M14 13l3.2 2.8" /></svg>,
  check: () => <svg viewBox="0 0 24 24" {...P}><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>,
  cross: () => <svg viewBox="0 0 24 24" {...P}><path d="M6 6l12 12M18 6L6 18" /></svg>,
  camera: () => <svg viewBox="0 0 24 24" {...P}><path d="M4 8h3l2-3h6l2 3h3v11H4z" /><circle cx="12" cy="13" r="3.5" /></svg>,
};
