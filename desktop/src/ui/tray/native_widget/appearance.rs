use std::collections::BTreeMap;

use serde::Serialize;

use crate::ui::tray::prefs::{PanelMaterial, TrayPrefs};
use crate::ui::tray::themes::{ThemeCatalogResponse, ThemeModeTokens};

type Palette = BTreeMap<&'static str, [u8; 4]>;

#[derive(Serialize)]
struct Appearance<'a> {
    mode: &'a str,
    material: PanelMaterial,
    light: Palette,
    dark: Palette,
}

fn component(value: &str, numeric_max: f32) -> Option<u8> {
    let (value, max) = value
        .strip_suffix('%')
        .map_or((value, numeric_max), |percent| (percent, 100.0));
    let normalized = value.parse::<f32>().ok()? / max;
    normalized
        .is_finite()
        .then(|| (normalized.clamp(0.0, 1.0) * 255.0).round() as u8)
}

fn rgba(raw: &str) -> Option<[u8; 4]> {
    let value = raw.trim();
    if let Some(hex) = value.strip_prefix('#') {
        if !hex.bytes().all(|c| c.is_ascii_hexdigit()) {
            return None;
        }
        let mut channels = [255; 4];
        let step = match hex.len() {
            3 | 4 => 1,
            6 | 8 => 2,
            _ => return None,
        };
        for (i, channel) in channels.iter_mut().take(hex.len() / step).enumerate() {
            let byte = u8::from_str_radix(&hex[i * step..(i + 1) * step], 16).ok()?;
            *channel = if step == 1 { byte * 17 } else { byte };
        }
        return Some(channels);
    }
    let values = value
        .strip_prefix("rgba(")
        .or_else(|| value.strip_prefix("rgb("))?
        .strip_suffix(')')?;
    let mut parts = values.split([',', ' ', '/']).filter(|v| !v.is_empty());
    let red = component(parts.next()?, 255.0)?;
    let green = component(parts.next()?, 255.0)?;
    let blue = component(parts.next()?, 255.0)?;
    let alpha = component(parts.next().unwrap_or("1"), 1.0)?;
    parts.next().is_none().then_some([red, green, blue, alpha])
}

fn palette(tokens: &ThemeModeTokens) -> Palette {
    [
        ("widget_glass", &tokens.widget_glass),
        ("solid", &tokens.solid),
        ("ink", &tokens.ink),
        ("sub", &tokens.sub),
        ("meta", &tokens.meta),
        ("hair", &tokens.hair),
        ("gitlab", &tokens.gitlab),
        ("jira", &tokens.jira),
        ("calendar", &tokens.calendar),
        ("sentry", &tokens.sentry),
        ("telegram", &tokens.telegram),
        ("confluence", &tokens.confluence),
        ("mail", &tokens.mail),
    ]
    .into_iter()
    .filter_map(|(role, value)| Some((role, rgba(value.as_deref()?)?)))
    .collect()
}

impl<'a> Appearance<'a> {
    fn new(prefs: &'a TrayPrefs, catalog: &'a ThemeCatalogResponse) -> Self {
        let material = match prefs.theme_surface.as_str() {
            "auto" | "macos" => prefs.theme_material,
            _ => PanelMaterial::Matte,
        };
        let mut appearance = Self {
            mode: &prefs.theme,
            material,
            light: Palette::new(),
            dark: Palette::new(),
        };
        if let Some(id) = prefs.theme_palette.strip_prefix("custom:")
            && let Some(pack) = catalog.custom_themes.iter().find(|pack| pack.id == id)
        {
            appearance.light = palette(&pack.light);
            appearance.dark = palette(&pack.dark);
        } else if prefs.theme_palette == "omarchy-live"
            && catalog.omarchy.detected
            && (prefs.theme == "auto" || prefs.theme == catalog.omarchy.appearance)
        {
            appearance.mode = &catalog.omarchy.appearance;
            let tokens = palette(&catalog.omarchy.tokens);
            if appearance.mode == "light" {
                appearance.light = tokens
            } else {
                appearance.dark = tokens
            }
        }
        appearance
    }
}

pub(in crate::ui::tray) fn publish_appearance(prefs: &TrayPrefs, catalog: &ThemeCatalogResponse) -> bool {
    let data = serde_json::to_vec(&Appearance::new(prefs, catalog))
        .expect("widget appearance contains only modes and sRGB colors");
    unsafe { serafima_widget_set_appearance(data.as_ptr(), data.len()) == 0 }
}

unsafe extern "C" {
    fn serafima_widget_set_appearance(bytes: *const u8, count: usize) -> i32;
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::tray::themes::CustomThemePack;

    #[test]
    fn only_selected_representable_colors_reach_the_widget() {
        let mut pack = CustomThemePack {
            id: "blue".into(),
            ..Default::default()
        };
        pack.light.ink = Some("#123".into());
        pack.dark.widget_glass = Some("rgba(0, 20, 46, 0.92)".into());
        pack.dark.sub = Some("var(--secondary)".into());
        let mut catalog = ThemeCatalogResponse {
            host_os: "macos".into(),
            themes_dir: "/private/path".into(),
            omarchy: Default::default(),
            custom_themes: vec![pack],
        };
        let mut prefs = TrayPrefs::default();
        assert!(Appearance::new(&prefs, &catalog).light.is_empty());
        prefs.theme_palette = "custom:blue".into();
        let result = serde_json::to_value(Appearance::new(&prefs, &catalog)).unwrap();
        assert_eq!(
            result,
            serde_json::json!({"mode":"auto","material":"glass","light":{"ink":[17,34,51,255]},"dark":{"widget_glass":[0,20,46,235]}})
        );
        catalog.custom_themes.clear();
        assert!(Appearance::new(&prefs, &catalog).dark.is_empty());
        assert!(rgba("#f🐈").is_none());
        assert!(rgba("rgba(12,0,2,NaN)").is_none());
        assert_eq!(rgba("rgb(100% 0% 20% / 25%)"), Some([255, 0, 51, 64]));
    }
}
