/**
 * Icon-rotation offset for `MotionExtension({ orient: true })`.
 *
 * The shader measures the plane's on-screen direction of travel as
 * phi = atan(dy, dx) (degrees counter-clockwise from screen-right, y up) and
 * hands deck.gl's IconLayer `phi + ORIENT_OFFSET_DEG` as the icon angle.
 * deck.gl rotates an icon counter-clockwise by its angle, and our icons are
 * drawn nose-up (pointing at 90°), so the nose ends up at 90° + angle. For the
 * nose to point at phi the offset must be -90.
 */
export const ORIENT_OFFSET_DEG = -90
