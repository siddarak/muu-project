"""Rebuild the August Citi Bike analysis, figures, report and destination finder."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,help='Override the bundled input/trips directory or CITIBIKE_DATA_DIR')
    parser.add_argument('--report-only',action='store_true',help='Regenerate figures and PDF from the supplied result tables')
    parser.add_argument('--authors',default=None,help='Group members, as they should appear in the report')
    a=parser.parse_args(); root=Path(__file__).resolve().parent
    if not a.report_only:
        from prepare import prepare
        from stations import run_stations
        from destinations import run_destinations
        (root/'results').mkdir(exist_ok=True)
        # Intermediate trip events and route arrays are only needed during fitting.
        with TemporaryDirectory(prefix='orie5530-citibike-') as tmp:
            work=Path(tmp); prepare(a.data_dir,root/'results',work)
            run_stations(root,work)
            run_destinations(root,work)
            from openings import compare as compare_openings
            from optimize_period import run as compare_periods
            from block_check import compare as compare_blocks
            compare_openings(root)
            compare_periods()
            compare_blocks(root)
    from figures import draw
    from report import make_report
    draw(root)
    roster=root/'authors.txt'
    if a.authors is not None:
        roster.write_text(a.authors.strip()+'\n')
    make_report(root,roster.read_text().strip() if roster.exists() else '')
    print(f'Report: {root / "Citi_Bike_report.pdf"}')


if __name__=='__main__': main()
