"""IES point-by-point electric lighting and south window daylight geometry."""

from functools import lru_cache
from pathlib import Path

import numpy as np

ZONES = ('window', 'middle', 'rear')
LAYOUTS = ('uniform', 'perimeter')
PRODUCT_NAME = 'Philips CoreLine Panel RC132V G6 36S/UE840 PSD W60L60 OC'
PRODUCT_URL = 'https://www.signify.com/global/prof/indoor-luminaires/recessed/led-panels/philips-coreline-panel-gen6/911401800287_EU/product'
IES_URL = 'https://api.microservices.signify.com/api/configurator/v2/getPhotometricAssets/ies?id=911401800287&locale=en_AA'
IES_PATH = Path(__file__).resolve().parent / 'data/lighting/signify_911401800287.ies'
MAINTENANCE_FACTOR = 0.80


@lru_cache
def photometry():
    source = IES_PATH.read_text(encoding='ascii')
    _, data = source.split('TILT=NONE', 1)
    values = np.array([float(value) for value in data.split()])
    n_vertical, n_horizontal, kind = map(int, values[3:6])
    if kind != 1 or n_horizontal != 1 or values[13 + n_vertical] != 0:
        raise ValueError('Expected rotationally symmetric Type C photometry.')
    angles = values[13:13 + n_vertical]
    candela = values[14 + n_vertical:14 + 2 * n_vertical] * values[2]
    if len(candela) != n_vertical or not np.all(np.diff(angles) > 0):
        raise ValueError('Invalid IES candela table.')
    return angles, candela, float(values[12])


def dimensions(office):
    width = office.south_wall_m2 / office.height_m
    return width, office.floor_area_m2 / width


def sensor_positions(office):
    width, depth = dimensions(office)
    return np.column_stack([np.full(3, width / 2), (np.arange(3) + 0.5) * depth / 3])


def fixtures(office, layout):
    width, depth = dimensions(office)
    x_margin, y_margin = {'uniform': (0.10, 1/6), 'perimeter': (0.055, 0.105)}[layout]
    xs = np.linspace(x_margin, 1 - x_margin, 5) * width
    ys = np.linspace(y_margin, 1 - y_margin, 3) * depth
    return np.array([(x, y) for y in ys for x in xs])


def workplane(office):
    width, depth = dimensions(office)
    xs = np.linspace(0.5, width - 0.5, round((width - 1) / 0.5) + 1)
    ys = np.linspace(0.5, depth - 0.5, round((depth - 1) / 0.5) + 1)
    return xs, ys


def electric_coefficients(points, office, layout):
    angles, candela, _ = photometry()
    offsets = points[:, None, :] - fixtures(office, layout)[None, :, :]
    drop = office.height_m - office.workplane_m
    distance2 = np.square(offsets).sum(axis=2) + drop ** 2
    cosine = drop / np.sqrt(distance2)
    beam_angle = np.rad2deg(np.arccos(cosine))
    illuminance = MAINTENANCE_FACTOR * np.interp(beam_angle, angles, candela) * cosine / distance2
    return illuminance.reshape(len(points), 3, 5).sum(axis=2)


def daylight(points, drivers, case, office, closed):
    width, depth = dimensions(office)
    x, y = points.T
    window_width = 0.8 * width
    window_head = office.height_m - 0.1
    window_sill = window_head - office.south_wall_m2 * case.wwr / window_width
    x_at_glass = x + drivers['sun_dx'].to_numpy()[:, None] * y
    z_at_glass = office.workplane_m + drivers['sun_dz'].to_numpy()[:, None] * y
    footprint = ((abs(x_at_glass - width / 2) <= window_width / 2)
                 & (z_at_glass >= window_sill) & (z_at_glass <= window_head)
                 & (drivers['south_direct'].to_numpy()[:, None] > 0))
    visibility = case.vlt * np.where(closed, office.blind_visible_factor, 1)
    diffuse_weight = np.exp(-y / office.diffuse_decay_m)
    diffuse_weight /= np.exp(-sensor_positions(office)[:, 1] / office.diffuse_decay_m).mean()
    # A small reflected beam term represents light entering the room outside the direct footprint.
    diffuse_flux = (office.diffuse_lm_w * drivers['south_diffuse'].to_numpy()
                    + 0.15 * office.direct_lm_w * drivers['south_direct'].to_numpy())
    diffuse = (diffuse_flux * office.utilization_factor * office.south_wall_m2 * case.wwr
               / office.floor_area_m2)[:, None] * diffuse_weight
    beam = office.direct_lm_w * drivers['direct_horizontal'].to_numpy()[:, None] * footprint
    return (diffuse + beam) * visibility[:, None], footprint & ~closed[:, None]


def light_output(daylight_lux, matrix, target_lux, minimum, dimming):
    if not dimming:
        return np.ones_like(daylight_lux)
    diagonal = matrix.diagonal()
    spill = matrix - np.diag(diagonal)
    output = np.ones_like(daylight_lux)
    for _ in range(12):
        required = (target_lux - daylight_lux - output @ spill.T) / diagonal
        output = 0.5 * output + 0.5 * np.clip(required, minimum, 1)
    return np.clip(output, minimum, 1)


def calculation_maps(case, drivers, office, hours):
    xs, ys = workplane(office)
    grid = np.array([(x, y) for y in ys for x in xs])
    sample = drivers.loc[hours]
    closed = (sample['south_direct'] + sample['south_diffuse']).to_numpy() >= (
        np.inf if case.blind == 'off' else float(case.blind)
    )
    grid_day, _ = daylight(grid, sample, case, office, closed)
    sensor_day, _ = daylight(sensor_positions(office), sample, case, office, closed)
    result = {'daylight': grid_day.round().astype(int).tolist()}
    for layout in LAYOUTS:
        matrix = electric_coefficients(sensor_positions(office), office, layout)
        output = light_output(sensor_day, matrix, office.target_lux,
                              office.min_light_fraction, case.dimming)
        electric = output @ electric_coefficients(grid, office, layout).T
        electric *= sample['occupied'].to_numpy()[:, None]
        result[layout] = (grid_day + electric).round().astype(int).tolist()
    return result
