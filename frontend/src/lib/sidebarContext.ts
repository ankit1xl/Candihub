import { createContext, useContext } from "react";

/** True while the desktop sidebar is folded to its icon rail, so it shows no labels or sub-menus. */
export const SidebarRailContext = createContext(false);
export const useSidebarRail = () => useContext(SidebarRailContext);
