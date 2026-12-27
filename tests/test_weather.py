"""What echo_weather hands the model: short lines and the figures an answer needs, not the provider's rows."""
import json
import time
import unittest
from datetime import timedelta

import test_experience  # noqa: F401 - bootstraps the package exactly like the existing suites
from homeassistant.util import dt as dt_util
from custom_components.echo_experience.core import forecast_brief
from test_native import Base


def hour(label, condition='cloudy', temperature=7.0, feels=5.2, chance=5, rain=0.0, wind=9.43, **extra):
    return label, {'condition': condition, 'temperature': temperature, 'apparent_temperature': feels, 'precipitation_probability': chance,
                   'precipitation': rain, 'wind_speed': wind, 'dew_point': 4.1, 'pressure': 1039.63, 'humidity': 82, 'uv_index': 1, 'wind_bearing': 203,
                   'wind_gust_speed': 14.98, **extra}


class ForecastBriefTest(unittest.TestCase):
    def test_one_short_line_an_hour_with_only_what_an_answer_uses(self):
        brief = forecast_brief([hour('13:00'), hour('14:00', temperature=7.4, feels=5.7, chance=6, wind=8.6)])
        self.assertEqual(brief['columns'], 'time,condition,temperature,feels_like,rain_chance_percent,rain_mm,wind_miles_per_hour')
        self.assertEqual(brief['forecast'], ['13:00,cloudy,7,5.2,5,0,6', '14:00,cloudy,7.4,5.7,6,0,5'])
        self.assertEqual(brief['summary'], {'high': 7.4, 'low': 7.0, 'rain': 'not expected (highest chance 6%)'})

    def test_the_wind_is_in_miles_per_hour_whatever_the_provider_uses(self):
        said = lambda unit, wind=13.39: forecast_brief([hour('13:00', wind=wind)], wind_unit=unit)['forecast'][0].split(',')[-1]
        self.assertEqual([said(u) for u in ('km/h', 'mph', 'm/s', 'kn', 'ft/s')], ['8', '13', '30', '15', '9'])
        self.assertEqual([said('Beaufort'), said(None), said('km/h', None), said('km/h', 0)], ['', '', '', '0'])

    def test_rain_is_named_with_when(self):
        dry = [hour(f'{h:02d}:00', chance=10) for h in range(9, 17)]
        self.assertEqual(forecast_brief(dry + [hour('17:00', 'rainy', chance=52, rain=0.08), hour('18:00', 'rainy', chance=55, rain=0.08)])['summary']['rain'],
                         'likely, 17:00 to 18:00 (up to 55% chance)')
        self.assertEqual(forecast_brief(dry + [hour('17:00', chance=35)])['summary']['rain'], 'possible, 17:00 (up to 35% chance)')
        self.assertEqual(forecast_brief(dry + [hour('17:00', chance=35), hour('18:00', 'rainy', chance=60)])['summary']['rain'],
                         'likely, 18:00 (up to 60% chance)')

    def test_a_week_gives_highs_and_lows_by_day(self):
        brief = forecast_brief([('Mon 07', {'condition': 'cloudy', 'temperature': 7.8, 'templow': 4.2, 'precipitation': None, 'precipitation_probability': 10, 'wind_speed': 9.07}),
                                ('Tue 08', {'condition': 'rainy', 'temperature': 8.7, 'templow': 8.2, 'precipitation': None, 'precipitation_probability': 60, 'wind_speed': 9.9})], daily=True)
        self.assertEqual(brief['columns'], 'day,condition,high,low,rain_chance_percent,rain_mm,wind_miles_per_hour')
        self.assertEqual(brief['forecast'], ['Mon 07,cloudy,7.8,4.2,10,,6', 'Tue 08,rainy,8.7,8.2,60,,6'])
        self.assertEqual(brief['summary'], {'high': 8.7, 'low': 4.2, 'rain': 'likely, Tue 08 (up to 60% chance)'})

    def test_what_a_provider_leaves_out_is_left_empty_not_made_up(self):
        brief = forecast_brief([('13:00', {'condition': 'sunny', 'temperature': 12}), ('14:00', {'datetime': 'x', 'temperature': None, 'precipitation_probability': None})])
        self.assertEqual(brief['forecast'], ['13:00,sunny,12,,,,', '14:00,,,,,,'])
        self.assertEqual(brief['summary'], {'high': 12.0, 'low': 12.0})
        self.assertEqual(forecast_brief([])['summary'], {})


class WeatherToolTest(Base):
    def seed(self):
        start = dt_util.now().replace(minute=0, second=0, microsecond=0)
        rows = [{'datetime': (start + timedelta(hours=h)).isoformat(), **hour('', chance=5 if h < 30 else 55)[1]} for h in range(48)]
        days = [{'datetime': (start + timedelta(days=d)).isoformat(), 'condition': 'cloudy', 'temperature': 8.0 + d, 'templow': 4.0, 'precipitation_probability': 10} for d in range(7)]
        self.runtime.forecasts['weather.home'] = {'entity_id': 'weather.home', 'source': 'Home', 'fetched_at': time.time(), 'condition': 'cloudy',
                                                  'temperature': 7.0, 'temperature_unit': '°C', 'wind_speed_unit': 'km/h', 'hourly': rows, 'daily': days}
        return start

    async def test_tomorrow_is_a_day_of_short_lines_and_the_view_is_still_shown(self):
        self.seed()
        result = await self.runtime.execute(self.kitchen, 'weather', {'period': 'tomorrow'})
        self.assertEqual((result['period'], result['source'], result['current_temperature']), ('tomorrow', 'Home', 7.0))
        self.assertEqual(len(result['forecast']), 24)
        self.assertRegex(result['forecast'][0], r'^00:00,cloudy,7,5\.2,\d+,0,6$')
        self.assertIn('rain', result['summary'])
        # A sixth of what the provider's rows came to (0.8 s of reading before the first word, against 0.2 s)
        self.assertLess(len(json.dumps(result)), 1500)
        self.assertNotIn('dew_point', json.dumps(result))
        shown = [e['result'] for e in self.fired('result') if e['result']['view'] == 'weather']
        self.assertEqual([(e['payload']) for e in shown], [{'period': 'tomorrow'}], 'the weather view is still published to the Echo')

    async def test_a_week_is_by_day(self):
        self.seed()
        result = await self.runtime.execute(self.kitchen, 'weather', {'period': 'week'})
        self.assertEqual(result['columns'].split(',')[0], 'day')
        self.assertEqual(len(result['forecast']), 7)
        self.assertEqual(result['summary']['high'], 14.0)


if __name__ == '__main__':
    unittest.main()
