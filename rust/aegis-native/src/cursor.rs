use serde::{Deserialize, Serialize};
use std::f64::consts::PI;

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

    let (arc_amp, perp_x, perp_y) = if preset.curve == Curve::Human && dist > 20.0 {
        ((dist * 0.03).min(6.0), -dy / dist, dx / dist)
    } else {
        (0.0, 0.0, 0.0)
    };

    let mut points = Vec::with_capacity(steps);
    for i in 1..=steps {
        let t = (i as f64) / (steps as f64);
        let eased = match preset.curve {
            Curve::EaseOut => 1.0 - (1.0 - t).powi(2),
            Curve::EaseInOut => 3.0 * t.powi(2) - 2.0 * t.powi(3),
            Curve::Human => 10.0 * t.powi(3) - 15.0 * t.powi(4) + 6.0 * t.powi(5),
            Curve::Linear => t,
        };

        let bow = if arc_amp != 0.0 {
            arc_amp * (PI * t).sin()
        } else {
            0.0
        };

        let px = (sx + dx * eased + perp_x * bow).round() as i32;
        let py = (sy + dy * eased + perp_y * bow).round() as i32;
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
}
