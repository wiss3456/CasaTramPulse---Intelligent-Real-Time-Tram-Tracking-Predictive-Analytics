"""Contrôles SQL de l'historique chargé."""
import argparse
import os
import psycopg


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--run-id',required=True)
    args=parser.parse_args()
    dsn=os.environ.get('CASATRAM_DB_DSN')
    if not dsn:
        parser.error('Définir CASATRAM_DB_DSN')
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT status,positions_count,trips_count,events_count,incidents_count FROM tram.simulation_runs WHERE run_id=%s',(args.run_id,))
            rec=cur.fetchone()
            if rec is None:
                raise ValueError('Run absent en base')
            print('Run:',args.run_id,rec)
            expected=[rec[1],rec[2],rec[3],rec[4]]
            tables=['gps_positions','vehicle_trips','station_events','incidents_ground_truth']
            actual=[]
            for table in tables:
                cur.execute(f'SELECT count(*) FROM tram.{table} WHERE run_id=%s',(args.run_id,))
                count=cur.fetchone()[0]
                actual.append(count)
                print(table,count)
            if rec[0] != 'COMPLETE' or actual != expected:
                raise RuntimeError('Nombre de lignes non conforme au manifeste chargé')
            cur.execute('SELECT count(DISTINCT vehicle_id) FROM tram.vehicle_trips WHERE run_id=%s',(args.run_id,))
            print('Rames distinctes:',cur.fetchone()[0])
            cur.execute('SELECT count(*) FROM tram.vehicle_latest_positions WHERE run_id=%s',(args.run_id,))
            print('Dernières positions par rame:',cur.fetchone()[0])
            cur.execute('SELECT count(*) FROM tram.gps_positions WHERE run_id=%s AND (NOT ST_IsValid(geom) OR ST_SRID(geom) != 4326)',(args.run_id,))
            if cur.fetchone()[0] != 0:
                raise RuntimeError('Géométries GPS invalides')
            print('VALIDATION OK')

if __name__=='__main__':
    main()
