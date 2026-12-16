use serde::{Deserialize, Serialize};

pub const DEFAULT_TICK_SEC: f64 = 0.005;

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Waypoint {
    pub x: i32,
    pub y: i32,
    pub sleep_after_sec: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Curve {
    Linear,
    EaseOut,
    EaseInOut,
    Human,
}

#[derive(Debug, Clone, Copy)]
struct SpeedPreset {
    min_ms: f64,
    max_ms: f64,
    px_per_sec: f64,
    curve: Curve,
}

fn min_jerk(u: f64) -> f64 {
    let c = u.clamp(0.0, 1.0);
    c.powi(3) * (10.0 - 15.0 * c + 6.0 * c.powi(2))
}

fn skew_time(t: f64, skew: f64) -> f64 {
    let c = t.clamp(0.0, 1.0);
    c + skew * c * (1.0 - c)
}

fn resolve_preset(speed: &str) -> (&'static str, SpeedPreset) {
    match speed.trim().to_ascii_lowercase().as_str() {
        "instant" => (
            "instant",
            SpeedPreset {
                min_ms: 0.0,
                max_ms: 0.0,
                px_per_sec: 0.0,
                curve: Curve::Linear,
            },
        ),
        "normal" => (
            "normal",
            SpeedPreset {
                min_ms: 70.0,
                max_ms: 420.0,
                px_per_sec: 1200.0,
                curve: Curve::EaseInOut,
            },
        ),
        "human" => (
            "human",
            SpeedPreset {
                min_ms: 140.0,
                max_ms: 750.0,
                px_per_sec: 750.0,
                curve: Curve::Human,
            },
        ),
        _ => (
            "fast",
            SpeedPreset {
                min_ms: 35.0,
                max_ms: 180.0,
                px_per_sec: 2600.0,
                curve: Curve::EaseOut,
            },
        ),
    }
}

/// Generate a list of cursor waypoints from `(start_x, start_y)` to `(end_x, end_y)`.
///
/// Uses a minimum-jerk velocity profile, asymmetric cubic-Bezier arc, and
/// subtle organic settling on `normal` and `human` presets while keeping
/// `instant` direct and endpoints exact.
///
/// Mirrors `backend/desktop/x11/mouse.py::interpolate_cursor_path`.
pub fn interpolate_cursor_path(
    start_x: f64,
    start_y: f64,
    end_x: f64,
    end_y: f64,
    speed: &str,
    tick_sec: f64,
) -> Vec<Waypoint> {
    let ex = end_x.round() as i32;
    let ey = end_y.round() as i32;
    let sx = start_x;
    let sy = start_y;

    let (preset_name, preset) = resolve_preset(speed);

    let dx = (ex as f64) - sx;
    let dy = (ey as f64) - sy;
    let dist = dx.hypot(dy);

    if preset_name == "instant" || dist < 1.0 || tick_sec <= 0.0 {
        return vec![Waypoint {
            x: ex,
            y: ey,
            sleep_after_sec: 0.0,
        }];
    }

    let min_sec = preset.min_ms / 1000.0;
    let max_sec = preset.max_ms / 1000.0;
    let duration = (dist / preset.px_per_sec.max(1.0)).clamp(min_sec, max_sec);
    let steps = ((duration / tick_sec).round() as usize).max(1);

    let isx = sx.round() as i64;
    let isy = sy.round() as i64;
    let ex_i64 = ex as i64;
    let ey_i64 = ey as i64;
    let hash = isx.wrapping_mul(73_856_093)
        ^ isy.wrapping_mul(19_349_663)
        ^ ex_i64.wrapping_mul(83_492_791)
        ^ ey_i64.wrapping_mul(297_121_507);
    let seed = (hash as u64) & 0xFFFF_FFFF;

    let arc_sign = if (seed & 1) == 0 { 1.0 } else { -1.0 };
    let arc_scale = 0.8 + 0.4 * ((((seed >> 1) & 0xFF) as f64) / 255.0);
    let settle_lat_sign = if ((seed >> 9) & 1) == 0 { 1.0 } else { -1.0 };
    let settle_scale = 0.80 + 0.40 * ((((seed >> 10) & 0xFF) as f64) / 255.0);

    let perp_x = -dy / dist;
    let perp_y = dx / dist;

    let (skew, b1, b2, t_arr, t_settle_start, overshoot_px, settle_lat_px) = match preset.curve {
        Curve::Human => {
            let arc_amp = if dist > 15.0 {
                (dist * 0.055).min(26.0) * arc_scale
            } else {
                0.0
            };
            let (ta, ts, ov, sl) = if dist >= 35.0 && steps >= 12 {
                let ov = (dist * 0.011).min(3.8) * settle_scale;
                (0.84, 0.70, ov, (ov * 0.42).min(1.6))
            } else {
                (1.0, 1.0, 0.0, 0.0)
            };
            (0.24, 1.40 * arc_amp, 0.35 * arc_amp, ta, ts, ov, sl)
        }
        Curve::EaseInOut => {
            let arc_amp = if dist > 20.0 {
                (dist * 0.032).min(14.0) * arc_scale
            } else {
                0.0
            };
            let (ta, ts, ov, sl) = if dist >= 60.0 && steps >= 12 {
                let ov = (dist * 0.004).min(1.5) * settle_scale;
                (0.90, 0.78, ov, (ov * 0.45).min(0.8))
            } else {
                (1.0, 1.0, 0.0, 0.0)
            };
            (0.18, 1.30 * arc_amp, 0.50 * arc_amp, ta, ts, ov, sl)
        }
        Curve::EaseOut => {
            let arc_amp = if dist > 25.0 {
                (dist * 0.014).min(5.0) * arc_scale
            } else {
                0.0
            };
            (0.40, 1.25 * arc_amp, 0.55 * arc_amp, 1.0, 1.0, 0.0, 0.0)
        }
        Curve::Linear => (0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0),
    };

    let eps = if overshoot_px > 0.0 {
        overshoot_px / dist
    } else {
        0.0
    };

    let mut points = Vec::with_capacity(steps);
    for i in 1..=steps {
        let t = (i as f64) / (steps as f64);
        let (long_progress, arc_u, lat_settle) = if preset.curve == Curve::Linear {
            (t, t, 0.0)
        } else if eps > 0.0 {
            let u_ballistic_raw = (t / t_arr).min(1.0);
            let u_ballistic = min_jerk(skew_time(u_ballistic_raw, skew));
            let (s_settle, lat_s) = if t > t_settle_start {
                let tau = (t - t_settle_start) / (1.0 - t_settle_start);
                (
                    -eps * min_jerk(tau),
                    settle_lat_sign * settle_lat_px * (16.0 * tau.powi(2) * (1.0 - tau).powi(2)),
                )
            } else {
                (0.0, 0.0)
            };
            ((1.0 + eps) * u_ballistic + s_settle, u_ballistic, lat_s)
        } else {
            let u_main = min_jerk(skew_time(t, skew));
            (u_main, u_main, 0.0)
        };

        let one_minus_u = 1.0 - arc_u;
        let bezier_bow = arc_sign
            * (3.0 * one_minus_u.powi(2) * arc_u * b1 + 3.0 * one_minus_u * arc_u.powi(2) * b2);
        let lateral = bezier_bow + lat_settle;

        let px = (sx + dx * long_progress + perp_x * lateral).round() as i32;
        let py = (sy + dy * long_progress + perp_y * lateral).round() as i32;
        let sleep_after_sec = if i < steps { tick_sec } else { 0.0 };

        points.push(Waypoint {
            x: px,
            y: py,
            sleep_after_sec,
        });
    }

    if let Some(last) = points.last_mut() {
        last.x = ex;
        last.y = ey;
    }

    points
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn instant_returns_single_terminal_waypoint() {
        let pts = interpolate_cursor_path(10.0, 20.0, 500.0, 400.0, "instant", DEFAULT_TICK_SEC);
        assert_eq!(
            pts,
            vec![Waypoint {
                x: 500,
                y: 400,
                sleep_after_sec: 0.0
            }]
        );
    }

    #[test]
    fn zero_distance_returns_single_waypoint() {
        let pts = interpolate_cursor_path(100.0, 200.0, 100.2, 200.3, "human", DEFAULT_TICK_SEC);
        assert_eq!(pts.len(), 1);
        assert_eq!(pts[0].x, 100);
        assert_eq!(pts[0].y, 200);
        assert_eq!(pts[0].sleep_after_sec, 0.0);
    }

    #[test]
    fn fast_and_human_end_at_exact_target_with_zero_final_sleep() {
        for speed in ["fast", "normal", "human", "unknown-fallback"] {
            let pts = interpolate_cursor_path(0.0, 0.0, 640.0, 360.0, speed, DEFAULT_TICK_SEC);
            assert!(pts.len() >= 2, "expected multiple steps for {speed}");
            let last = pts.last().expect("non-empty waypoints");
            assert_eq!(last.x, 640);
            assert_eq!(last.y, 360);
            assert_eq!(last.sleep_after_sec, 0.0);
            for wp in &pts[..pts.len() - 1] {
                assert_eq!(wp.sleep_after_sec, DEFAULT_TICK_SEC);
            }
        }
    }

    #[test]
    fn velocity_profile_starts_and_ends_smoothly() {
        for speed in ["fast", "normal", "human"] {
            let pts = interpolate_cursor_path(0.0, 0.0, 600.0, 400.0, speed, DEFAULT_TICK_SEC);
            let mut prev = (0.0_f64, 0.0_f64);
            let mut step_dists = Vec::with_capacity(pts.len());
            for wp in &pts {
                let d = ((wp.x as f64) - prev.0).hypot((wp.y as f64) - prev.1);
                step_dists.push(d);
                prev = (wp.x as f64, wp.y as f64);
            }
            let peak = step_dists.iter().copied().fold(0.0_f64, f64::max);
            let first = step_dists[0];
            let last = *step_dists.last().unwrap();
            assert!(
                first < peak * 0.4,
                "{speed}: first step {first} not much smaller than peak {peak}"
            );
            assert!(
                last < peak * 0.4,
                "{speed}: last step {last} not much smaller than peak {peak}"
            );
        }
    }

    #[test]
    fn human_and_normal_curve_with_bezier_arc_and_organic_settle() {
        let pts_human = interpolate_cursor_path(0.0, 0.0, 600.0, 0.0, "human", DEFAULT_TICK_SEC);
        let max_abs_y_human = pts_human.iter().map(|wp| wp.y.abs()).max().unwrap_or(0);
        let max_x_human = pts_human.iter().map(|wp| wp.x).max().unwrap_or(0);
        assert!(
            max_abs_y_human >= 4,
            "expected visible cubic-Bezier arc on human preset, got {max_abs_y_human}"
        );
        assert!(
            max_x_human > 600 && max_x_human <= 606,
            "expected subtle overshoot (1..6px) on human preset, got max_x={max_x_human}"
        );
        assert_eq!(pts_human.last().unwrap().x, 600);
        assert_eq!(pts_human.last().unwrap().y, 0);

        let pts_normal = interpolate_cursor_path(0.0, 0.0, 600.0, 0.0, "normal", DEFAULT_TICK_SEC);
        let max_abs_y_normal = pts_normal.iter().map(|wp| wp.y.abs()).max().unwrap_or(0);
        assert!(
            max_abs_y_normal >= 2,
            "expected subtle cubic-Bezier arc on normal preset, got {max_abs_y_normal}"
        );
        assert_eq!(pts_normal.last().unwrap().x, 600);
        assert_eq!(pts_normal.last().unwrap().y, 0);

        let pts_fast = interpolate_cursor_path(0.0, 0.0, 600.0, 0.0, "fast", DEFAULT_TICK_SEC);
        let max_x_fast = pts_fast.iter().map(|wp| wp.x).max().unwrap_or(0);
        assert!(
            max_x_fast <= 600,
            "fast preset should not overshoot, got max_x={max_x_fast}"
        );
    }

    #[test]
    fn short_moves_and_preset_ordering_behave_cleanly() {
        let short_pts =
            interpolate_cursor_path(100.0, 100.0, 112.0, 105.0, "human", DEFAULT_TICK_SEC);
        assert_eq!(short_pts.last().unwrap().x, 112);
        assert_eq!(short_pts.last().unwrap().y, 105);
        for wp in &short_pts {
            assert!(wp.x >= 99 && wp.x <= 113);
            assert!(wp.y >= 99 && wp.y <= 106);
        }

        let fast_len =
            interpolate_cursor_path(0.0, 0.0, 400.0, 300.0, "fast", DEFAULT_TICK_SEC).len();
        let norm_len =
            interpolate_cursor_path(0.0, 0.0, 400.0, 300.0, " NORMAL ", DEFAULT_TICK_SEC).len();
        let human_len =
            interpolate_cursor_path(0.0, 0.0, 400.0, 300.0, "human", DEFAULT_TICK_SEC).len();
        assert!(norm_len > fast_len);
        assert!(human_len > norm_len);
    }
}
