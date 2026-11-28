//! Tray presence states and procedural status-bar RGBA icon renderer.

use serde::{Deserialize, Serialize};

pub const ICON_SIZE: u32 = 44;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TrayPresence {
    Idle,
    Thinking,
    Attention,
    Degraded,
    Offline,
}

impl TrayPresence {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::Thinking => "thinking",
            Self::Attention => "attention",
            Self::Degraded => "degraded",
            Self::Offline => "offline",
        }
    }
}

pub fn presence_tooltip(presence: TrayPresence) -> &'static str {
    match presence {
        TrayPresence::Idle => "Серафима - на связи",
        TrayPresence::Thinking => "Серафима - думает",
        TrayPresence::Attention => "Серафима - есть важное",
        TrayPresence::Degraded => "Серафима - есть сбой источника",
        TrayPresence::Offline => "Серафима - нет связи с сервером",
    }
}

fn smooth_step(edge0: f32, edge1: f32, x: f32) -> f32 {
    let t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn band_alpha(dist: f32, inner: f32, outer: f32) -> f32 {
    smooth_step(inner - 0.8, inner + 0.4, dist) * (1.0 - smooth_step(outer - 0.4, outer + 0.8, dist))
}

fn disc_alpha(dist: f32, radius: f32) -> f32 {
    1.0 - smooth_step(radius - 0.8, radius + 0.6, dist)
}

fn blend_pixel(pixel: &mut [u8], rgb: [u8; 3], alpha: f32) {
    let a = (alpha.clamp(0.0, 1.0) * 255.0).round() as u8;
    if a > pixel[3] {
        if cfg!(target_os = "macos") {
            pixel[0] = 0;
            pixel[1] = 0;
            pixel[2] = 0;
        } else {
            pixel[0] = rgb[0];
            pixel[1] = rgb[1];
            pixel[2] = rgb[2];
        }
        pixel[3] = a;
    }
}

pub fn render_tray_rgba(presence: TrayPresence) -> Vec<u8> {
    let size = ICON_SIZE as i32;
    let mut pixels = vec![0u8; (ICON_SIZE * ICON_SIZE * 4) as usize];
    let center = (size as f32 - 1.0) / 2.0;

    let (ring_rgb, core_rgb, badge_rgb, base_alpha) = match presence {
        TrayPresence::Idle => ([245, 247, 250], [190, 200, 215], None, 1.0f32),
        TrayPresence::Thinking => ([96, 165, 250], [56, 189, 248], Some([56, 189, 248]), 1.0),
        TrayPresence::Attention => ([255, 255, 255], [249, 115, 22], Some([249, 115, 22]), 1.0),
        TrayPresence::Degraded => ([248, 113, 113], [239, 68, 68], Some([239, 68, 68]), 1.0),
        TrayPresence::Offline => ([210, 216, 226], [0, 0, 0], None, 0.62),
    };

    for y in 0..size {
        for x in 0..size {
            let dx = x as f32 - center;
            let dy = y as f32 - center;
            let dist = (dx * dx + dy * dy).sqrt();
            let idx = ((y * size + x) * 4) as usize;

            let bdx = x as f32 - 33.5;
            let bdy = y as f32 - 33.5;
            let badge_dist = (bdx * bdx + bdy * bdy).sqrt();
            let badge_cutout = badge_rgb.is_some() && badge_dist < 8.2;

            let mut ring_a = band_alpha(dist, 10.6, 15.8) * base_alpha;
            if presence == TrayPresence::Offline && (dx + dy).abs() < 3.4 {
                ring_a = 0.0;
            }
            if presence == TrayPresence::Thinking && dy > 2.0 && dx.abs() < 6.0 {
                ring_a = 0.0;
            }
            if badge_cutout {
                ring_a = 0.0;
            }
            if ring_a > 0.0 {
                blend_pixel(&mut pixels[idx..idx + 4], ring_rgb, ring_a);
            }

            match presence {
                TrayPresence::Offline => {}
                TrayPresence::Degraded => {
                    let in_bar = dx.abs() <= 1.8 && (-6.6..=1.2).contains(&dy);
                    let dot_dist = (dx * dx + (dy - 4.8) * (dy - 4.8)).sqrt();
                    let core_a = if in_bar { 1.0 } else { disc_alpha(dot_dist, 2.0) };
                    if core_a > 0.0 {
                        blend_pixel(&mut pixels[idx..idx + 4], core_rgb, core_a);
                    }
                }
                _ => {
                    let core_a = disc_alpha(dist, 5.6) * base_alpha;
                    if core_a > 0.0 {
                        blend_pixel(&mut pixels[idx..idx + 4], core_rgb, core_a);
                    }
                }
            }

            if let Some(badge) = badge_rgb {
                let badge_radius = if presence == TrayPresence::Thinking { 4.8 } else { 6.0 };
                let badge_a = disc_alpha(badge_dist, badge_radius);
                if badge_a > 0.0 {
                    blend_pixel(&mut pixels[idx..idx + 4], badge, badge_a);
                }
            }
        }
    }
    pixels
}
