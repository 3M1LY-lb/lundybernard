from datetime import date
from json import dumps, loads
from unittest import TestCase
from unittest.mock import Mock, call, patch, sentinel

from tools.activity_graph import (
    ActivityChart,
    ContributionCalendar,
    ContributionHistory,
    Curve,
    Point,
    _one_two_five,
    main,
)

SRC = 'tools.activity_graph'


def _connection(has_next=False, cursor='C1', nodes=()):
    return {
        'pageInfo': {'hasNextPage': has_next, 'endCursor': cursor},
        'nodes': list(nodes),
    }


def _page(issues_next=False, issue_cursor='IS1'):
    return {
        'contributionCalendar': {'weeks': []},
        'commitContributionsByRepository': [],
        'pullRequestContributions': _connection(cursor='PR1'),
        'pullRequestReviewContributions': _connection(cursor='RV1'),
        'issueContributions': _connection(issues_next, issue_cursor),
    }


SERIES = {
    'Commits': {'2026-08-31': 4, '2026-09-01': 1, '2026-09-02': 0},
    'Pull requests': {'2026-08-31': 1, '2026-09-01': 1, '2026-09-02': 0},
    'Reviews': {'2026-08-31': 1, '2026-09-01': 0, '2026-09-02': 0},
    'Issues': {'2026-08-31': 0, '2026-09-01': 0, '2026-09-02': 0},
}


def _rounded(points):
    return [
        Point(point.x, round(point.y, 2), point.day, point.count)
        for point in points
    ]


class MainTests(TestCase):
    """Unit tests for tools.activity_graph.main."""

    def setUp(t) -> None:  # pylint: disable=arguments-renamed
        for target in (
            'ActivityChart',
            'ContributionHistory',
            'Path',
            'datetime',
            'getenv',
        ):
            patcher = patch(f'{SRC}.{target}', autospec=True)
            setattr(t, target, patcher.start())
            t.addCleanup(patcher.stop)
        t.getenv.return_value = 'TOKEN'
        t.datetime.now.return_value.date.return_value = date(2026, 9, 2)

    def test_window(t) -> None:
        main(['--out', 'chart.svg'])

        t.ContributionHistory.assert_called_once_with(
            ('lundybernard', '3M1LY-lb'),
            date(2026, 8, 2),
            date(2026, 9, 1),
            'TOKEN',
        )
        t.getenv.assert_called_once_with('GH_TOKEN', '')

    def test_output(t) -> None:
        with t.subTest('given path'):
            main(['--out', 'chart.svg'])

            t.ActivityChart.assert_called_once_with(
                t.ContributionHistory.return_value.daily_totals,
                t.ContributionHistory.return_value.series,
            )
            t.Path.assert_called_once_with('chart.svg')
            t.Path.return_value.write_text.assert_called_once_with(
                t.ActivityChart.return_value.svg, encoding='utf-8'
            )

        with t.subTest('default path'):
            t.Path.reset_mock()

            main([])

            t.Path.assert_called_once_with('activity.svg')


class ContributionHistoryTests(TestCase):
    """Unit tests for tools.activity_graph.ContributionHistory."""

    def setUp(t) -> None:  # pylint: disable=arguments-renamed
        patcher = patch(f'{SRC}.ContributionCalendar', autospec=True)
        t.ContributionCalendar = patcher.start()
        t.addCleanup(patcher.stop)
        t.ch = ContributionHistory(
            ('alpha', 'beta'),
            date(2026, 8, 31),
            date(2026, 9, 2),
            'TOKEN',
        )

    def test_calendars(t) -> None:
        calendar = t.ContributionCalendar.return_value

        t.assertEqual(t.ch.calendars, (calendar, calendar))
        t.assertEqual(
            t.ContributionCalendar.call_args_list,
            [
                call('alpha', date(2026, 8, 31), date(2026, 9, 2), 'TOKEN'),
                call('beta', date(2026, 8, 31), date(2026, 9, 2), 'TOKEN'),
            ],
        )

    def test_daily_totals(t) -> None:
        first = Mock(spec=['daily_counts'])
        first.daily_counts = {'2026-08-30': 9, '2026-08-31': 4}
        second = Mock(spec=['daily_counts'])
        second.daily_counts = {'2026-08-31': 7, '2026-09-02': 1}
        t.ch.calendars = (first, second)

        t.assertEqual(
            t.ch.daily_totals,
            {'2026-08-31': 11, '2026-09-01': 0, '2026-09-02': 1},
        )

    def test_window(t) -> None:
        t.assertEqual(
            t.ch.window,
            ('2026-08-31', '2026-09-01', '2026-09-02'),
        )

    def test_series(t) -> None:
        first = Mock(spec=['series'])
        first.series = {
            'Commits': {'2026-08-30': 9, '2026-08-31': 2},
            'Issues': {'2026-09-02': 1},
        }
        second = Mock(spec=['series'])
        second.series = {'Commits': {'2026-08-31': 5}}
        t.ch.calendars = (first, second)

        t.assertEqual(
            t.ch.series,
            {
                'Commits': {
                    '2026-08-31': 7,
                    '2026-09-01': 0,
                    '2026-09-02': 0,
                },
                'Issues': {
                    '2026-08-31': 0,
                    '2026-09-01': 0,
                    '2026-09-02': 1,
                },
            },
        )


class ContributionCalendarTests(TestCase):
    """Unit tests for tools.activity_graph.ContributionCalendar."""

    def setUp(t) -> None:  # pylint: disable=arguments-renamed
        for target in ('Request', 'urlopen'):
            patcher = patch(f'{SRC}.{target}', autospec=True)
            setattr(t, target, patcher.start())
            t.addCleanup(patcher.stop)
        t.reply = t.urlopen.return_value.__enter__.return_value
        t.cc = ContributionCalendar(
            'alpha',
            date(2026, 8, 31),
            date(2026, 9, 2),
            'TOKEN',
        )

    def test_pages(t) -> None:
        with t.subTest('one request'):
            last = _page()
            t.reply.read.return_value = dumps(
                {'data': {'user': {'contributionsCollection': last}}}
            ).encode()

            t.assertEqual(t.cc.pages, (last,))

            t.assertEqual(
                t.Request.call_args.args,
                ('https://api.github.com/graphql',),
            )
            t.assertEqual(
                t.Request.call_args.kwargs['headers'],
                {
                    'Authorization': 'bearer TOKEN',
                    'Content-Type': 'application/json',
                },
            )
            body = loads(t.Request.call_args.kwargs['data'])
            t.assertEqual(
                body['variables'],
                {
                    'login': 'alpha',
                    'from': '2026-08-31T00:00:00Z',
                    'to': '2026-09-02T23:59:59Z',
                    'prCursor': None,
                    'reviewCursor': None,
                    'issueCursor': None,
                },
            )
            for field in (
                'contributionCalendar',
                'commitContributionsByRepository',
                'pullRequestContributions',
                'pullRequestReviewContributions',
                'issueContributions',
            ):
                t.assertIn(field, body['query'])

        with t.subTest('follows the cursor of an unread connection'):
            t.cc = ContributionCalendar(
                'alpha',
                date(2026, 8, 31),
                date(2026, 9, 2),
                'TOKEN',
            )
            more, last = _page(True, 'IS2'), _page()
            t.reply.read.side_effect = [
                dumps(
                    {'data': {'user': {'contributionsCollection': page}}}
                ).encode()
                for page in (more, last)
            ]

            t.assertEqual(t.cc.pages, (more, last))

            body = loads(t.Request.call_args.kwargs['data'])
            t.assertEqual(body['variables']['issueCursor'], 'IS2')

    def test_daily_counts(t) -> None:
        t.cc.pages = (
            {
                'contributionCalendar': {
                    'weeks': [
                        {
                            'contributionDays': [
                                {'date': '2026-08-31', 'contributionCount': 4},
                                {'date': '2026-09-01', 'contributionCount': 0},
                            ]
                        },
                        {
                            'contributionDays': [
                                {'date': '2026-09-02', 'contributionCount': 7},
                            ]
                        },
                    ]
                }
            },
        )

        t.assertEqual(
            t.cc.daily_counts,
            {'2026-08-31': 4, '2026-09-01': 0, '2026-09-02': 7},
        )

    def test_series(t) -> None:
        with t.subTest('counts every page, commits once'):
            t.cc.pages = (
                {
                    'commitContributionsByRepository': [
                        {
                            'contributions': {
                                'pageInfo': {'hasNextPage': False},
                                'nodes': [
                                    {
                                        'occurredAt': '2026-08-31T10:00:00Z',
                                        'commitCount': 3,
                                    },
                                    {
                                        'occurredAt': '2026-09-01T09:00:00Z',
                                        'commitCount': 2,
                                    },
                                ],
                            }
                        },
                        {
                            'contributions': {
                                'pageInfo': {'hasNextPage': False},
                                'nodes': [
                                    {
                                        'occurredAt': '2026-08-31T12:00:00Z',
                                        'commitCount': 4,
                                    },
                                ],
                            }
                        },
                    ],
                    'pullRequestContributions': {
                        'nodes': [{'occurredAt': '2026-08-31T08:00:00Z'}]
                    },
                    'pullRequestReviewContributions': {'nodes': []},
                    'issueContributions': {
                        'nodes': [{'occurredAt': '2026-09-02T08:00:00Z'}]
                    },
                },
                {
                    'commitContributionsByRepository': [
                        {
                            'contributions': {
                                'pageInfo': {'hasNextPage': False},
                                'nodes': [
                                    {
                                        'occurredAt': '2026-09-02T10:00:00Z',
                                        'commitCount': 99,
                                    },
                                ],
                            }
                        },
                    ],
                    'pullRequestContributions': {
                        'nodes': [{'occurredAt': '2026-08-31T09:00:00Z'}]
                    },
                    'pullRequestReviewContributions': {'nodes': []},
                    'issueContributions': {'nodes': []},
                },
            )

            t.assertEqual(
                t.cc.series,
                {
                    'Commits': {'2026-08-31': 7, '2026-09-01': 2},
                    'Pull requests': {'2026-08-31': 2},
                    'Reviews': {},
                    'Issues': {'2026-09-02': 1},
                },
            )

        with t.subTest('an unread commit page'):
            t.cc = ContributionCalendar(
                'alpha',
                date(2026, 8, 31),
                date(2026, 9, 2),
                'TOKEN',
            )
            t.cc.pages = (
                {
                    'commitContributionsByRepository': [
                        {
                            'contributions': {
                                'pageInfo': {'hasNextPage': True},
                                'nodes': [],
                            }
                        },
                    ],
                },
            )

            with t.assertRaisesRegex(
                RuntimeError, 'more commits than one page'
            ):
                _ = t.cc.series


class ActivityChartTests(TestCase):
    """Unit tests for tools.activity_graph.ActivityChart."""

    def setUp(t) -> None:  # pylint: disable=arguments-renamed
        t.ac = ActivityChart(
            {'2026-09-02': 0, '2026-08-31': 6, '2026-09-01': 2},
            SERIES,
        )

    def test_ceiling(t) -> None:
        t.ac._grid_steps = (1, 2, 5)
        ret = t.ac.ceiling
        t.assertEqual(ret, 5)

    @patch(f'{SRC}._one_two_five', autospec=True)
    def test__grid_steps(t, one_two_five: Mock) -> None:
        t.ac._largest = 6
        one_two_five.return_value = iter((1, 2))

        ret = t.ac._grid_steps

        t.assertEqual(ret, (1, 2))
        one_two_five.assert_called_once_with(6)

    def test__largest(t) -> None:
        with t.subTest('the daily total'):
            ret = t.ac._largest
            t.assertEqual(ret, 6)

        with t.subTest('a type above the daily total'):
            t.ac.daily_counts = {'2026-08-31': 2}
            t.ac.series = {'Commits': {'2026-08-31': 9}}
            t.ac.__dict__.pop('_largest', None)

            ret = t.ac._largest

            t.assertEqual(ret, 9)

        with t.subTest('no days'):
            t.ac.daily_counts = {}
            t.ac.series = {}
            t.ac.__dict__.pop('_largest', None)

            ret = t.ac._largest

            t.assertEqual(ret, 0)

    def test_points(t) -> None:
        t.ac.ceiling = 10

        ret = t.ac.points

        t.assertEqual(
            _rounded(ret),
            [
                Point(44.0, 89.09, '2026-08-31', 6),
                Point(462.0, 166.12, '2026-09-01', 2),
                Point(880.0, 266.0, '2026-09-02', 0),
            ],
        )

    def test__y(t) -> None:
        t.ac.ceiling = 10

        with t.subTest('zero on the baseline'):
            ret = t.ac._y(0)
            t.assertEqual(ret, 266.0)

        with t.subTest('the ceiling at the top'):
            ret = t.ac._y(10)
            t.assertEqual(ret, 48.0)

        with t.subTest('a count between on the log scale'):
            ret = t.ac._y(1)
            t.assertAlmostEqual(ret, 202.98, places=2)

    def test_series_points(t) -> None:
        t.ac.ceiling = 10

        ret = t.ac.series_points

        t.assertEqual(
            tuple(ret),
            ('Commits', 'Pull requests', 'Reviews', 'Issues'),
        )
        t.assertEqual(
            _rounded(ret['Commits']),
            [
                Point(44.0, 119.68, '2026-08-31', 4),
                Point(462.0, 202.98, '2026-09-01', 1),
                Point(880.0, 266.0, '2026-09-02', 0),
            ],
        )

    def test__ticks(t) -> None:
        with t.subTest('every 1-2-5 step up to the ceiling'):
            t.ac._grid_steps = (1, 2, 5, 10)
            t.ac.ceiling = 10

            ret = t.ac._ticks

            t.assertEqual(ret, (0, 1, 2, 5, 10))

        with t.subTest('eight labels at most'):
            t.ac._grid_steps = (1, 2, 5, 10, 20, 50, 100)
            t.ac.ceiling = 100
            t.ac.__dict__.pop('_ticks', None)

            ret = t.ac._ticks

            t.assertEqual(ret, (0, 1, 2, 5, 10, 20, 50, 100))

        with t.subTest('powers of ten and the ceiling past eight labels'):
            t.ac._grid_steps = (1, 2, 5, 10, 20, 50, 100, 200)
            t.ac.ceiling = 200
            t.ac.__dict__.pop('_ticks', None)

            ret = t.ac._ticks

            t.assertEqual(ret, (0, 1, 10, 100, 200))

        with t.subTest('a power of ten as the ceiling'):
            t.ac._grid_steps = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)
            t.ac.ceiling = 1000
            t.ac.__dict__.pop('_ticks', None)

            ret = t.ac._ticks

            t.assertEqual(ret, (0, 1, 10, 100, 1000))

    def test_legend(t) -> None:
        t.assertEqual(
            t.ac.legend,
            (
                ('Total', 8),
                ('Commits', 5),
                ('Pull requests', 2),
                ('Reviews', 1),
                ('Issues', 0),
            ),
        )

    @patch(f'{SRC}.Curve', autospec=True)
    def test_svg(t, curve: Mock) -> None:
        total = (
            Point(44.0, 100.0, '2026-08-31', 6),
            Point(462.0, 200.0, '2026-09-01', 2),
            Point(880.0, 266.0, '2026-09-02', 0),
        )
        commits = (
            Point(44.0, 150.0, '2026-08-31', 4),
            Point(462.0, 250.0, '2026-09-01', 1),
            Point(880.0, 266.0, '2026-09-02', 0),
        )
        t.ac.points = total
        t.ac._subtitle = 'subtitle'
        t.ac.series_points = {
            'Commits': commits,
            'Pull requests': (),
            'Reviews': (),
            'Issues': (),
        }
        curve.side_effect = [
            Mock(spec=Curve, path='total path'),
            Mock(spec=Curve, path='Commits path'),
            Mock(spec=Curve, path='Pull requests path'),
            Mock(spec=Curve, path='Reviews path'),
            Mock(spec=Curve, path='Issues path'),
        ]
        calls = [call(total), call(commits), call(()), call(()), call(())]

        with t.subTest('document'):
            svg = t.ac.svg

            t.assertTrue(svg.startswith('<svg '), svg[:40])
            t.assertTrue(svg.endswith('</svg>\n'), svg[-40:])
            t.assertIn('viewBox="0 0 900 330"', svg)
            t.assertIn('>Recent Contributions<', svg)
            t.assertIn('#26a641', svg)
            t.assertEqual(curve.call_args_list, calls)
            t.assertIn(
                '<path d="total path" fill="none"'
                ' stroke="#26a641" stroke-width="2"',
                svg,
            )
            t.assertIn('<title>2026-08-31: 6</title>', svg)
            t.assertIn('<title>2026-09-02: 0</title>', svg)
            t.assertIn('>08-31<', svg)
            t.assertIn('>09-02<', svg)
            t.assertIn('y="288"', svg)

        with t.subTest('a group per series, the types under the total'):
            svg = t.ac.svg

            t.assertIn('<g aria-label="Total">', svg)
            for name in ('Commits', 'Pull requests', 'Reviews', 'Issues'):
                start = svg.index(f'<g aria-label="{name}">')
                group = svg[start : svg.index('</g>', start)]
                t.assertIn(f'<path d="{name} path" fill="none"', group)
            t.assertIn(
                '<desc>2026-08-31: 4\n2026-09-01: 1\n2026-09-02: 0</desc>',
                svg,
            )
            t.assertIn(
                '<path d="Commits path" fill="none"'
                ' stroke="#2a78d6" stroke-width="1.5"',
                svg,
            )
            t.assertIn('stroke-dasharray="5 3"', svg)
            t.assertLess(
                svg.index('aria-label="Commits"'),
                svg.index('aria-label="Total"'),
            )

        with t.subTest('the total fill sits under the type lines'):
            svg = t.ac.svg

            t.assertIn(
                '<path d="total path L880.0,266 L44.0,266 Z" fill="#26a641"',
                svg,
            )
            t.assertLess(
                svg.index('fill-opacity'),
                svg.index('aria-label="Commits"'),
            )
            t.assertLess(
                svg.index('aria-label="Issues"'),
                svg.index('aria-label="Total"'),
            )

        with t.subTest('legend'):
            svg = t.ac.svg

            t.assertIn('y="318"', svg)
            t.assertIn('>Total 8</text>', svg)
            t.assertIn('>Pull requests 2</text>', svg)

        with t.subTest('a subtitle at the end of the title line'):
            svg = t.ac.svg
            t.assertIn(
                '<text x="880" y="27" fill="#8b949e"'
                ' font-family="Segoe UI, Helvetica, Arial, sans-serif"'
                ' font-size="12" text-anchor="end">subtitle</text>',
                svg,
            )

        with t.subTest('gridlines carry round counts on the log scale'):
            t.ac.ceiling = 100
            t.ac._ticks = (0, 20, 100)
            t.ac.__dict__.pop('svg', None)
            curve.side_effect = None

            svg = t.ac.svg

            t.assertIn('<line x1="44" y1="266.0" x2="880" y2="266.0"', svg)
            t.assertIn('<line x1="44" y1="122.2" x2="880" y2="122.2"', svg)
            t.assertIn('<line x1="44" y1="48.0" x2="880" y2="48.0"', svg)
            for label in ('0', '20', '100'):
                t.assertIn(f'>{label}</text>', svg)

        with t.subTest('one day label in five'):
            curve.side_effect = None
            days = {f'2026-08-0{day}': 0 for day in range(1, 8)}
            t.ac = ActivityChart(days, {name: days for name in SERIES})

            svg = t.ac.svg

            t.assertIn('>08-01<', svg)
            t.assertIn('>08-06<', svg)
            t.assertIn('>08-07<', svg)
            t.assertNotIn('>08-03<', svg)

    @patch(f'{SRC}.LOGINS', ('alpha', 'beta'))
    def test__subtitle(t) -> None:
        ret = t.ac._subtitle
        t.assertEqual(ret, 'Combined contributions of alpha and beta')

    @patch(f'{SRC}.Curve', autospec=True)
    def test__total_path(t, curve: Mock) -> None:
        t.ac.points = sentinel.points
        curve.return_value.path = 'total path'

        ret = t.ac._total_path

        t.assertEqual(ret, 'total path')
        curve.assert_called_once_with(sentinel.points)


class CurveTests(TestCase):
    """Unit tests for tools.activity_graph.Curve."""

    def setUp(t) -> None:  # pylint: disable=arguments-renamed
        t.curve = Curve(
            (
                Point(0.0, 90.0, 'first', 1),
                Point(30.0, 60.0, 'peak', 2),
                Point(60.0, 90.0, 'last', 1),
            )
        )

    def test_path(t) -> None:
        with t.subTest('a cubic segment per interval'):
            t.curve._tangents = (-1.0, 0.0, 1.0)

            ret = t.curve.path

            t.assertEqual(
                ret,
                'M0.0,90.0 C10.0,80.0 20.0,60.0 30.0,60.0'
                ' C40.0,60.0 50.0,80.0 60.0,90.0',
            )

        with t.subTest('one point'):
            t.curve._points = (Point(0.0, 90.0, 'only', 1),)
            t.curve._tangents = ()
            t.curve.__dict__.pop('path', None)

            ret = t.curve.path

            t.assertEqual(ret, 'M0.0,90.0')

    def test__tangents(t) -> None:
        with t.subTest('one per point'):
            t.curve._secants = (-2.0, 1.0, 4.0)

            ret = t.curve._tangents

            t.assertEqual(ret, (-2.0, 0.0, 2.5, 4.0))

        with t.subTest('one point'):
            t.curve._secants = ()
            t.curve.__dict__.pop('_tangents', None)

            ret = t.curve._tangents

            t.assertEqual(ret, ())

    def test__secants(t) -> None:
        ret = t.curve._secants
        t.assertEqual(ret, (-1.0, 1.0))

    def test__tangent(t) -> None:
        with t.subTest('level at a turn'):
            ret = t.curve._tangent(-1.0, 1.0)
            t.assertEqual(ret, 0.0)

        with t.subTest('level beside a flat side'):
            ret = t.curve._tangent(2.0, 0.0)
            t.assertEqual(ret, 0.0)

        with t.subTest('the mean of the side slopes'):
            ret = t.curve._tangent(1.0, 2.0)
            t.assertEqual(ret, 1.5)

        with t.subTest('three times the gentler side at most'):
            ret = t.curve._tangent(1.0, 11.0)
            t.assertEqual(ret, 3.0)

        with t.subTest('a falling run keeps its sign'):
            ret = t.curve._tangent(-11.0, -1.0)
            t.assertEqual(ret, -3.0)


class OneTwoFiveTests(TestCase):
    """Unit tests for tools.activity_graph._one_two_five."""

    def test_rounds_up_to_a_step(t) -> None:
        ret = tuple(_one_two_five(6))
        t.assertEqual(ret, (1, 2, 5, 10))

    def test_stops_at_a_step(t) -> None:
        ret = tuple(_one_two_five(50))
        t.assertEqual(ret, (1, 2, 5, 10, 20, 50))

    def test_crosses_a_power_of_ten(t) -> None:
        ret = tuple(_one_two_five(101))
        t.assertEqual(ret, (1, 2, 5, 10, 20, 50, 100, 200))

    def test_one_step_for_zero(t) -> None:
        ret = tuple(_one_two_five(0))
        t.assertEqual(ret, (1,))
