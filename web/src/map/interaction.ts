// Any of these means the visitor has taken the controls: stop spinning for good.
// (A drag always starts with mousedown/touchstart, so no 'dragstart' needed.)
export const INTERACTION_EVENTS = ['mousedown', 'touchstart', 'wheel'] as const
