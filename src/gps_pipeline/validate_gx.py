"""Great Expectations sur Parquet source : rapporte les violations sans supprimer le brut."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def validate_frame(df: pd.DataFrame) -> dict:
    import great_expectations as gx
    mandatory = ['vehicle_id','trip_id','timestamp','speed_kmh','source']
    missing = sorted(set(mandatory + ['latitude','longitude']) - set(df.columns))
    if missing:
        return {'passed': False, 'missing_columns': missing, 'results': []}
    context = gx.get_context(mode='ephemeral')
    source = context.data_sources.add_pandas('gps_source')
    asset = source.add_dataframe_asset(name='gps_parquet')
    batch = asset.add_batch_definition_whole_dataframe('whole').get_batch(batch_parameters={'dataframe':df})
    rules = [
        gx.expectations.ExpectColumnValuesToNotBeNull(column='vehicle_id'),
        gx.expectations.ExpectColumnValuesToNotBeNull(column='trip_id'),
        gx.expectations.ExpectColumnValuesToNotBeNull(column='timestamp'),
        gx.expectations.ExpectColumnValuesToBeBetween(column='latitude',min_value=-90,max_value=90),
        gx.expectations.ExpectColumnValuesToBeBetween(column='longitude',min_value=-180,max_value=180),
        gx.expectations.ExpectColumnValuesToBeBetween(column='speed_kmh',min_value=0,max_value=100),
        gx.expectations.ExpectColumnValuesToBeInSet(column='source',value_set=['simulated'])
    ]
    results = []
    for rule in rules:
        checked = batch.validate(rule)
        results.append({'rule':type(rule).__name__, 'success':bool(checked.success),
                        'unexpected_count':checked.result.get('unexpected_count')})
    return {'passed': all(r['success'] for r in results), 'rows':len(df), 'results':results}


def validate_run(run_id: str, root: Path = ROOT) -> dict:
    ref = root / 'data' / 'simulated' / 'reference' / run_id
    days = sorted(ref.glob('date=*/gps_positions.parquet'))
    if not days: raise FileNotFoundError(ref)
    output = {'run_id':run_id,'days':{},'passed':True}
    for file in days:
        # Échantillon complet par jour; si très grand, implémenter des lots
        df = pd.read_parquet(file)
        result = validate_frame(df)
        output['days'][file.parent.name] = result
        output['passed'] = output['passed'] and result['passed']
    report = root / 'reports' / 'gps_pipeline' / f'{run_id}_gx_report.json'
    report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(json.dumps(output,indent=2,ensure_ascii=False),encoding='utf-8')
    print(f'GX : {"PASS" if output["passed"] else "WARN"} | rapport : {report}')
    return output

if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--reference-name',required=True)
    parser.add_argument('--strict',action='store_true',help='Quitter avec erreur si une règle échoue')
    a=parser.parse_args()
    result=validate_run(a.reference_name)
    if a.strict and not result['passed']:
        raise SystemExit(2)
