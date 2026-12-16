import datetime, signal, pprint, uuid, sys, os, time
#sys.path.append('/home/xf06bm/.ipython/bmm_tools/src/')
sys.path.insert(0,'/home/xf06bm/.ipython/bmm_tools/src/')
sys.path.append('/home/xf06bm/.ipython/profile_collection/startup')

crudehack =  ['/home/xf06bm/.cache/rattler/cache/envs/bmm-profile-collection-1916936126467812483/envs/terminal/bin',
              '/home/xf06bm/.cache/rattler/cache/envs/bmm-profile-collection-1916936126467812483/envs/terminal/lib/python312.zip',
              '/home/xf06bm/.cache/rattler/cache/envs/bmm-profile-collection-1916936126467812483/envs/terminal/lib/python3.12',
              '/home/xf06bm/.cache/rattler/cache/envs/bmm-profile-collection-1916936126467812483/envs/terminal/lib/python3.12/lib-dynload',
              '/home/xf06bm/.cache/rattler/cache/envs/bmm-profile-collection-1916936126467812483/envs/terminal/lib/python3.12/site-packages']
crudehack.reverse()
for x in crudehack:
    sys.path.insert(2,x)

#pprint.pprint(sys.path)

#from bluesky_kafka import RemoteDispatcher
from bluesky_kafka.consume import BasicConsumer
import nslsii
import nslsii.kafka_utils

from tiled.client import from_uri
bmm_catalog = from_uri('https://tiled.nsls2.bnl.gov/api/v1/metadata/bmm/migration')
#bmm_catalog = from_uri('https://tiled.nsls2.bnl.gov/api/v1/metadata/bmm/raw')

import matplotlib.pyplot as plt
import bmm_plot

import matplotlib               # trust environment to set backend correctly

# capture Ctrl-c to exit kafka polling loop semi-gracefully
def handler(signal, frame):
    print('Exiting Kafka consumer')
    sys.exit(0)
signal.signal(signal.SIGINT, handler)

import logging
logger = logging.getLogger('BMM plot manager logger')
logger.setLevel(logging.INFO)

from file_logger import add_handler, clear_logger, establish_logger
sh = logging.StreamHandler()
add_handler(sh, logger)



from xafs_sequence import XAFSSequence
xafsseq = XAFSSequence()
xafsseq.catalog = bmm_catalog
xafsseq.logger = logger

from glancing_angle_stage import GlancingAngle
ga = GlancingAngle()
ga.logger = logger

from align_wheel import AlignWheel
aw = AlignWheel()
aw.logger = logger

be_verbose = True
doing = None

from bmm_live import LineScan, XAFSScan, XRF, AreaScan, XRR, mythen_plot, xrr_plot
ls  = LineScan()
ls.logger = logger
xs  = XAFSScan()
xs.logger = logger
ts  = LineScan()
ts.logger = logger
xrf = XRF()
xrf.logger = logger
asc = AreaScan()
asc.logger = logger

xrr = XRR()
xrr.logger = logger

from tools import peakfit, rectanglefit, stepfit, flatten_message

if os.getenv('USER') == 'workflow-bmm':
    matplotlib.use('Agg')


# these two lines allow a stale plot to remain interactive and prevent
# the current plot from stealing focus.  thanks to Tom:
# https://nsls2.slack.com/archives/C02D9V72QH1/p1674589090772499
plt.ion()
plt.rcParams["figure.raise_window"] = False

from slack import refresh_slack, describe_slack, test_slack

def plot_from_kafka_messages(beamline_acronym):

    def examine_message(consumer, doctype, doc):
        global doing, be_verbose
        # print(
        #     f"\n[{datetime.datetime.now().isoformat(timespec='seconds')}] document topic: {doctype}\n"
        #     f"contents: {pprint.pformat(doc)}\n"
        # )
        name, message = doc
        # print('========', name)
        # if be_verbose is True:
        #     print('\n\nVerbose mode is on:')
        #     pprint.pprint(message)
        #     print('\n')

        if name == 'bmm':
            if any(x in message for x in ('xafs_sequence', 'glancing_angle', 'align_wheel', 'wafer', 'mono_calibration',
                                          'xrfat', 'linescan', 'xafsscan', 'timescan', 'xrf', 'areascan', 'close',
                                          'logger', 'refresh_slack', 'describe_slack', 'test_slack', 'show_metadata',
                                          'peakfit', 'stepfit', 'rectanglefit', 'reset_rois',
                                          'backend', 'xrr', 'xrr_alignment', 'xrr_calibration_plot', 'mythen_plot', 'xrrplot')) :
                if be_verbose is True:
                    print(f'\n[{datetime.datetime.now().isoformat(timespec="seconds")}]\n{pprint.pformat(message, compact=True)}')
                else:
                    print(f'\n[{datetime.datetime.now().isoformat(timespec="seconds")}]') # \ndossier : {message["dossier"]}')

            if 'xafs_sequence' in message:
                if message['xafs_sequence'] == 'start':
                    xafsseq.start(element     = message['element'],
                                  edge        = message['edge'],
                                  folder      = message['folder'],
                                  workspace   = message['workspace'],
                                  repetitions = message['repetitions'],
                                  mode        = message['mode'])
                elif message['xafs_sequence'] == 'stop':
                    xafsseq.stop(filename=message['filename'])
                elif message['xafs_sequence'] == 'add':
                    xafsseq.add(message['uid'])

            # elif 'xafs_visualization' in message:
            #     xafs_visualization.gridded_plot(uid=message['xafs_visualization'], element=message['element'],
            #                                     edge=message['edge'], folder=message['folder'],
            #                                     mode=message['mode'], catalog=bmm_catalog)
                    
            elif 'glancing_angle' in message:
                if message['glancing_angle'] == 'linear':
                    ga.plot_linear(**message)
                elif message['glancing_angle'] == 'pitch':
                    ga.plot_pitch(**message)
                elif message['glancing_angle'] == 'fluo':
                    ga.plot_fluo(**message)
                elif message['glancing_angle'] == 'start':
                    ga.start(**message)
                elif message['glancing_angle'] == 'stop':
                    ga.stop()

            elif 'align_wheel' in message:
                if message['align_wheel'] == 'start':
                    aw.start(**message)
                elif message['align_wheel'] == 'stop':
                    aw.stop()
                else:
                    aw.plot_rectangle(**message)

            elif 'wafer' in message:
                bmm_plot.wafer_plot(**message)

            elif 'mono_calibration' in message:
                bmm_plot.mono_calibration_plot(**message)

            elif 'xrfat' in message:
                bmm_plot.xrfat(catalog=bmm_catalog, **message)

            elif 'linescan' in message:
                _end_station = 'xas'
                if '_end_station' in message:
                    _end_station = message['_end_station']
                if message['linescan'] == 'start':
                    ls.start(**message)
                    doing = 'linescan'
                elif message['linescan'] == 'stop':
                    ls.stop(catalog=bmm_catalog, **message)
                    doing = None

            elif 'xafsscan' in message:
                if message['xafsscan'] == 'start':
                    xs.start(**message)
                    doing = 'xafsscan'
                elif message['xafsscan'] == 'next':
                    xs.Next(**message)
                elif message['xafsscan'] == 'stop':
                    xs.stop(catalog=bmm_catalog, **message)
                    doing = None

            elif 'timescan' in message:
                if message['timescan'] == 'start':
                    ts.motor = None
                    ts.start(**message)
                    doing = 'timescan'
                elif message['timescan'] == 'stop':
                    ts.stop(catalog=bmm_catalog, **message)
                    doing = None

            elif 'areascan' in message:
                if message['areascan'] == 'start':
                    asc.motor = None
                    asc.start(**message)
                    doing = 'areascan'
                elif message['areascan'] == 'stop':
                    asc.stop(catalog=bmm_catalog, **message)
                    #bmm_plot.plot_areascan(bmm_catalog, message['uid'])
                    doing = None

            elif 'xrf' in message:
                if message['xrf'] == 'plot':
                    xrf.plot(catalog=bmm_catalog, **message)
                elif message['xrf'] == 'quickplot':
                    xrf.quickplot(add=message['add'], only=message['only'],
                                  energy=message['energy'], el=message['element'], ed=message['edge'],
                                  roi_min=message['roi_min'], roi_size=message['roi_size'])
                elif message['xrf'] == 'write':
                    xrf.to_xdi(catalog=bmm_catalog, uid=message['uid'], filename=message['filename'])
                    
            elif 'xrr' in message:
                if message['xrr'] == 'start':
                    xrr.start(**message)
                    doing = 'xrr'
                elif message['xrr'] == 'stop':
                    xrr.stop(catalog=bmm_catalog, **message)
                    doing = None

            elif 'xrrplot' in message:
                xrr_plot(bmm_catalog, message['uid'])
                    
            elif 'xrr_alignment' in message:
                with_refl=False
                if 'with_refl' in message: with_refl = message['with_refl']
                delta=None
                if 'delta' in message: delta = message['delta']
                stub=None
                if 'stub' in message: stub = message['stub']
                folder='snapshots'
                if 'folder' in message: folder = message['folder']
                angle=None
                if 'angle' in message: angle = message['angle']
                xrr.alignment(catalog=bmm_catalog,
                              uid=message['uid'],
                              motor=message['motor'],
                              detector=message['detector'],
                              delta=delta,
                              with_refl=with_refl,
                              angle=angle,
                              stub=stub,
                              folder=folder)

            elif 'xrr_calibration_plot' in message:
                xrr.calibration_plot(catalog=bmm_catalog, uid=message['uid'], motor=message['motor'],
                                     detector=message['detector'], stub=message['stub'])

            elif 'mythen_plot' in message:
                mythen_plot(roi=message['roi'], xmin=message['xmin'], xmax=message['xmax'])
                    
            elif 'reset_rois' in message:
                xrf.reset_rois()
                
            elif 'peakfit' in message:
                if 'spinner' in message:
                    spinner = message['spinner']
                else:
                    spinner = None
                if 'rate' in message:
                    rate = message['rate']
                else:
                    rate = False
                peakfit(catalog = bmm_catalog,
                        uid     = message['uid'],
                        motor   = message['motor_name'],
                        signal  = message['signal'],
                        choice  = message['choice'],
                        spinner = spinner,
                        rate    = rate,
                        ga      = ga)
                    
            elif 'rectanglefit' in message:
                if 'drop' in message:
                    drop = message['drop']
                else:
                    drop = None
                rectanglefit(catalog = bmm_catalog,
                             uid     = message['uid'],
                             motor   = message['motor_name'],
                             signal  = message['signal'],
                             drop    = drop,
                             aw      = aw)

            elif 'stepfit' in message:
                if 'spinner' in message:
                    spinner = message['spinner']
                else:
                    spinner = None
                if 'saveplot' in message:
                    saveplot = message['saveplot']
                else:
                    saveplot = False
                fname  = message['fname']  if 'fname'  in message else None
                folder = message['folder'] if 'folder' in message else 'snapshots'
                stepfit(catalog  = bmm_catalog,
                        uid      = message['uid'],
                        motor    = message['motor_name'],
                        signal   = message['signal'],
                        spinner  = spinner,
                        fname    = fname,
                        folder   = folder,
                        ga       = ga)


                    
            elif 'verbose' in message:
                be_verbose = message['verbose']

            elif 'show_metadata' in message:
                print(bmm_catalog[message['uid']].metadata)
                
            elif 'close' in message:
                if message['close'] == 'all':
                    plt.close('all')
                elif message['close'] == 'line':
                    ls.close_all_lineplots()
                elif message['close'] == 'last':
                    plt.close(ls.plots[-1])


            elif 'logger' in message:
                if message['logger'] == 'start':
                    establish_logger(logger, folder=message['folder'])
                    #logger.info('established dossier logger')

                elif message['logger'] == 'clear':
                    #logger.info('clearing filehandler from logger')
                    clear_logger(logger)

                #elif message['logger'] == 'entry':
                #    logger.info(message['text'])

            elif 'refresh_slack' in message:
                _end_station = 'xas'
                if '_end_station' in message:
                    _end_station = message['_end_station']
                time_it = False
                if 'time_it' in message:
                    time_it = message['time_it']
                refresh_slack(end_station=_end_station, time_it=time_it)
                    
            elif 'describe_slack' in message:
                _end_station = 'xas'
                if '_end_station' in message:
                    _end_station = message['_end_station']
                describe_slack(end_station=_end_station)

            elif 'test_slack' in message:
                _end_station = 'xas'
                if '_end_station' in message:
                    _end_station = message['_end_station']
                test_slack(end_station=_end_station)

            elif 'backend' in message:
                print(matplotlib.get_backend())
                

                    
            # elif 'resting_state' in message:
            #     if doing == 'timescan':
            #         ts.stop()
            #     elif doing == 'xafsscan':
            #         xs.stop()
            #     elif doing == 'linescan':
            #         ts.stop()
            #     #elif doing == 'areascan':
            #     doing = None

        # for live plotting, need to capture and parse event
        # documents. use the global state variable "doing"
        # to keep track of which plotting chore needs to be done.
        elif 'event' in name:
            if name == 'event_page':
                message = flatten_message(message)
            if doing is None:
                pass
            elif doing == 'linescan':
                ##pprint.pprint(message)
                ls.add(**message)
            elif doing == 'xafsscan':
                #pprint.pprint(message)
                xs.add(**message)
            elif doing == 'timescan':
                #pprint.pprint(message)
                ts.add(**message)
            elif doing == 'areascan':
                #pprint.pprint(message)
                asc.add(**message)
            elif doing == 'xrr':
                #pprint.pprint(message)
                xrr.add(**message)
            else:
                pass
                
        if name == 'stop':
            pass
        
    ## end of examine_message ##################################################################
    
    kafka_config = nslsii.kafka_utils._read_bluesky_kafka_config_file(config_file_path="/etc/bluesky/kafka.yml")

    # this consumer should not be in a group with other consumers
    #   so generate a unique consumer group id for it
    unique_group_id = f"echo-{beamline_acronym}-{str(uuid.uuid4())[:8]}"

    kafka_consumer = BasicConsumer(
        topics            = [f"{beamline_acronym}.bluesky.runengine.documents", f"{beamline_acronym}.test"],
        bootstrap_servers = kafka_config["bootstrap_servers"],
        group_id          = unique_group_id,
        consumer_config   = kafka_config["runengine_producer_config"],
        process_message   = examine_message,
    )

    try:
        kafka_consumer.start_polling(work_during_wait=lambda : plt.pause(.1))
    except KeyboardInterrupt:
        print('\n\nExiting Kafka consumer (plotting tool)')
        return()

#print(sys.path)
print(f'{bmm_catalog.is_sql = }')
print(f'{bmm_catalog.uri = }')
print('Ready to receive documents...')
plot_from_kafka_messages('bmm')
