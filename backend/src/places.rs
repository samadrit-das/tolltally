use std::sync::OnceLock;

const CITIES: &str = include_str!("geonames-cities.tsv");
const RADIUS_KM: f64 = 25.0;

struct City {
    latitude: f64,
    longitude: f64,
    name: &'static str,
    region: &'static str,
    country: &'static str,
}

pub(crate) fn nearby_city([longitude, latitude]: [f64; 2]) -> Option<String> {
    static INDEX: OnceLock<Vec<City>> = OnceLock::new();
    let cities = INDEX.get_or_init(|| {
        let mut cities: Vec<_> = CITIES
            .lines()
            .filter(|line| !line.starts_with('#'))
            .filter_map(|line| {
                let fields: Vec<_> = line.split('\t').collect();
                let [latitude, longitude, name, region, country] = fields.as_slice() else {
                    return None;
                };
                Some(City {
                    latitude: latitude.parse().ok()?,
                    longitude: longitude.parse().ok()?,
                    name,
                    region,
                    country,
                })
            })
            .collect();
        cities.sort_unstable_by(|a, b| a.latitude.total_cmp(&b.latitude));
        cities
    });
    let latitude_window = RADIUS_KM / 110.0;
    let latitude_cos = latitude.to_radians().cos();
    let start = cities.partition_point(|city| city.latitude < latitude - latitude_window);
    let end = cities.partition_point(|city| city.latitude <= latitude + latitude_window);
    let (city, _) = cities[start..end]
        .iter()
        .filter_map(|city| {
            let lat_delta = ((city.latitude - latitude).to_radians() / 2.0).sin();
            let lon_delta = ((city.longitude - longitude).to_radians() / 2.0).sin();
            let distance = 12_742.0
                * (lat_delta * lat_delta
                    + latitude_cos * city.latitude.to_radians().cos() * lon_delta * lon_delta)
                    .clamp(0.0, 1.0)
                    .sqrt()
                    .asin();
            (distance <= RADIUS_KM).then_some((city, distance))
        })
        .min_by(|a, b| a.1.total_cmp(&b.1))?;
    let region = if city.region.is_empty() {
        city.country
    } else {
        city.region
    };
    Some(format!("Near {}, {}", city.name, region))
}

#[cfg(test)]
mod tests {
    use super::nearby_city;

    #[test]
    fn finds_nearby_places_without_labeling_distant_coordinates() {
        assert_eq!(
            nearby_city([-87.747108, 41.66841]).as_deref(),
            Some("Near Alsip, IL")
        );
        assert!(nearby_city([-78.27308, 39.810383]).is_some());
        assert_eq!(nearby_city([0.0, 0.0]), None);
    }
}
