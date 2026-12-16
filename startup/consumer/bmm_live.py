import os, json, time
from matplotlib import get_backend
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.patches import Rectangle
#from mpl_multitab import MplTabs
import numpy, pandas
from scipy.ndimage import center_of_mass
from scipy import optimize

from ophyd import EpicsSignal, EpicsSignalRO, EpicsSignalWithRBV


import xraylib
import datetime
from bluesky import __version__ as bluesky_version

from slack import img_to_slack
from tools import experiment_folder, echo_slack, file_resource, profile_configuration, rkvs

from bmm_tools.tools.periodictable import Z_number, edge_number
from bmm_tools.devices.attenuators import KNOWN_ATTENUATION

#from nslsii.kafka_utils import _read_bluesky_kafka_config_file
#from bluesky_kafka.produce import BasicProducer
import pprint

# import redis
# bmm_redis = profile_configuration['services']['bmm_redis']
# rkvs = redis.Redis(host=bmm_redis, port=6379, db=0)



class LineScan():
    '''Manage the live plot for a motor scan or a time scan.

    Before yielding from the basic scan type, issue a kafka document
    indicating the start of the scan.  This document will look
    something like this:

      {'linescan' : 'start', ... }

    where the ... elides the various arguments used to construct the
    desired plot.

    Every time an event document from BlueSky is observed, call the
    add method, which will parse the event document, extract the
    latest data point, add it correctly to the data arrays, and redraw
    the plot.

    After the basic scan finishes, issue a kafka document indicating
    the end of the scan.  This document will look
    something like this:

      {'linescan' : 'end',}

    This is a single scan plot.  Over plotting of successive scans is
    not currently supported.

    This works for time scans as well as motor scans.  Those two scan
    types plot the same sorts of signals on the y-axis.  If the
    "motor" attribute is None, then a time scan (with time in seconds
    on the x-axis) will be displayed.

    attributes
    ==========
    ongoing (bool)
      a flag indicating whether a line or time scan is in progress

    xdata (list)
      a list containing all x-axis values measured thus far

    ydata (list)
      a list containing all y-axis values measured thus far

    motor (str)
      the name of the motor in motion or None for a time scan

    numerator (str)
      the name of the detector being plotted, something like io, it,
      ir, if, xs, xs1, xs4, xs7 ...

    denominator (str or int)
      the name of the signal used to normalize the numerator
      signal. for most plots, this would be "i0", for a plot of the
      reference detector, this would be 'it'. For an plot of a signal
      without a normalization signal (I0) for example, this should be
      1.

    figure (mpl figure object)
      this will hold the reference to the active figure object

    axes (mpl axis object)
      this will hold the reference to the active axis object

    line (mpl line object)
      this will hold the reference to the active line object

    description (str)
      a generated string used in the figure title

    xs1, xs2, xs3, xs4, xs5, xs6, xs7, xs8 (strs)
      strings identifying the names of the fluorescence ROIs for the
      current state of the photon delivery system.  these will be
      fetched from redis.

    plots (list)
      a list of the matplotlib figure objects still on screen

    initial (float)
      the time in epoch seconds of the first point of a time scan

    '''
    ongoing     = False
    xdata       = []
    ydata       = []
    motor       = None
    numerator   = None
    denominator = 1
    figure      = None
    axes        = None
    line        = None
    line2       = None
    line3       = None
    linetr      = None
    description = None
    xs1, xs2, xs3, xs4, xs5, xs6, xs7, xs8 = None, None, None, None, None, None, None, None
    plots       = []
    initial     = 0
    detector    = 7
    add_refl    = False

    transmission_like = ('It', 'Transmission', 'Trans')
    fluorescence_like = ('If', 'Xs', 'Xs1', 'Fluorescence', 'Flourescence', 'Fluo', 'Flou', 'Dante', 'Pips')
    yield_like        = ('Iy', 'Yield')

    def start(self, **kwargs):
        #if self.figure is not None:
        #    plt.close(self.figure.number)
        self.ongoing = True
        self.xdata = []
        self.ydata = []
        self.y2data = []
        self.y3data = []
        self.trdata = []
        if 'motor' in kwargs: self.motor = kwargs['motor']
        self.add_refl = False
        if 'add_refl' in kwargs: self.add_refl = kwargs['add_refl']
        self.numerator = kwargs['detector'].capitalize()
        if self.numerator == 'Mythen':
            self.add_refl = True
        if self.numerator == 'Mca_full':
            self.add_refl = False
        self.denominator = None
        self.figure = plt.figure()
        if self.motor is not None:
            cid = self.figure.canvas.mpl_connect('button_press_event', self.interpret_click)
            #cid = BMMuser.fig.canvas.mpl_disconnect(cid)
        try:
            self.stack = kwargs['stack']
        except:
            self.stack = False
        self.plots.append(self.figure.number)
        if self.numerator not in self.fluorescence_like or self.stack is False:
            self.axes = self.figure.add_subplot(111)
            self.axes.set_facecolor((0.95, 0.95, 0.95))
            if self.add_refl is False:
                self.line, = self.axes.plot([],[])
            else:
                self.line,  = self.axes.plot([],[], label='dir', marker='^')
                self.line2, = self.axes.plot([],[], label='refl', marker='v')
                
        self.initial = 0
        self.fluo_detector = ''
        if 'fluo_detector' in kwargs:
            self.fluo_detector = kwargs['fluo_detector']

        self.detector = rkvs.get('BMM:xspress3').decode('utf-8')
        if self.detector == '1' and self.numerator in self.fluorescence_like:
            self.numerator = 'Xs1'

        self.xs1 = rkvs.get('BMM:user:xs1').decode('utf-8')
        self.xs2 = rkvs.get('BMM:user:xs2').decode('utf-8')
        self.xs3 = rkvs.get('BMM:user:xs3').decode('utf-8')
        self.xs4 = rkvs.get('BMM:user:xs4').decode('utf-8')
        self.xs5 = rkvs.get('BMM:user:xs5').decode('utf-8')
        self.xs6 = rkvs.get('BMM:user:xs6').decode('utf-8')
        self.xs7 = rkvs.get('BMM:user:xs7').decode('utf-8')
        self.xs8 = rkvs.get('BMM:user:xs8').decode('utf-8')


        ## todo:  bicron, new ion chambers, both

        ## transmission: plot It/I0
        if self.numerator in self.transmission_like:
            self.numerator = 'It'
            self.description = 'transmission'
            self.denominator = 'I0'
            self.axes.set_ylabel(f'{self.numerator}/{self.denominator}')

        ## I0: plot just I0
        elif self.numerator == 'I0':
            self.description = 'I0'
            self.denominator = None
            self.axes.set_ylabel(self.numerator)

        ## reference: plot just Ir
        elif self.numerator == 'Ir':
            self.description = 'reference'
            self.denominator = None
            self.axes.set_ylabel(self.numerator)

        ## yield: plot Iy/I0
        elif self.numerator == 'Iy':
            self.description = 'yield'
            self.denominator = 'I0'
            self.axes.set_ylabel(f'{self.numerator}/{self.denominator}')

        ## pin diode: plot Diode/I0
        elif self.numerator == 'Diode':
            self.description = 'pin diode'
            self.denominator = 'I0'
            self.axes.set_ylabel(f'{self.numerator}/{self.denominator}')

        ## Bicron
        elif self.numerator == 'Bicron':
            self.description = 'Bicron'
            self.denominator = None
            self.axes.set_ylabel(self.numerator)

        # ## pips: plot pips/I0
        # elif self.numerator == 'Pips':
        #     self.description = 'PIPS'
        #     self.denominator = 'I0'
        #     self.axes.set_ylabel(f'{self.numerator}/{self.denominator}')

        elif self.numerator == 'Eiger':
            self.line.set_label('dir (ROI2)')
            self.line2, = self.axes.plot([],[], label='refl (ROI3)')
            self.description = 'specular (ROI3)'
            self.denominator = None
            self.axes.set_ylabel(self.numerator)
            self.axes.legend(loc='best', shadow=True)

        ## split ion chamber
        elif self.numerator == 'Ic1':
            self.line.set_label('Ita')
            self.line2, = self.axes.plot([],[], label='Itb')
            self.description = 'split ion chamber (channel A)'
            self.denominator = 'I0'
            self.axes.set_ylabel(f'Ita/{self.denominator}')
            self.axes.legend(loc='best', shadow=True)

        elif self.numerator == 'Mythen':
            self.description = 'reflectivity'
            self.denominator = None
            self.axes.set_ylabel(f'{self.numerator} count rate')
            self.axes.legend(loc='best', shadow=True)
            
        elif self.numerator == 'Mca_full':
            self.line.set_label('mca_full')
            self.numerator = 'Mca_full'
            self.description = 'MCA full'
            self.denominator = None
            self.axes.set_ylabel('MCA full count rate')
            self.axes.legend(loc='best', shadow=True)
            
        elif self.numerator == 'Dir':
            self.line.set_label('dir')
            self.numerator = 'Dir'
            self.description = 'Direct beam'
            self.denominator = None
            self.axes.set_ylabel('Direct beam count rate')
            self.axes.legend(loc='best', shadow=True)
            

        elif self.stack is False and self.numerator in self.fluorescence_like:
            self.description = 'fluorescence (SDD)'
            self.denominator = 'I0'
            self.axes.set_ylabel('fluorescence / I0')


        ## fluorescence (4 channel): plot sum(If)/I0
        ##xs1, xs2, xs3, xs4 = rkvs.get('BMM:user:xs1'), rkvs.get('BMM:user:xs2'), rkvs.get('BMM:user:xs3'), rkvs.get('BMM:user:xs4')
        elif self.stack is True and self.numerator in self.fluorescence_like:

            if get_backend().lower() == 'agg':
                self.figure.set_figheight(9.5)
                self.figure.set_figwidth(5.5)
            else:
                self.figure.canvas.manager.window.setGeometry(2240, 1887, 600, 963)
            self.gs = gridspec.GridSpec(2,1)
            self.fl = self.figure.add_subplot(self.gs[0, 0])
            self.fl.grid(which='major', axis='both')
            self.fl.set_facecolor((0.95, 0.95, 0.95))
            self.fl.set_ylabel('fluorescence (SDD)')

            self.tr = self.figure.add_subplot(self.gs[1, 0])
            self.tr.grid(which='major', axis='both')
            self.tr.set_facecolor((0.95, 0.95, 0.95))
            self.tr.set_ylabel('transmission')

            if self.fluo_detector == '1-element SDD':
                self.line, = self.fl.plot([],[])
                self.line.set_label(rkvs.get('BMM:user:xs8').decode('utf-8'))
                self.line2  = self.fl.plot([],[], label='K8')
                self.line3  = self.fl.plot([],[], label='OCR')
                self.linetr, = self.tr.plot([],[], label='trans')
                self.numerator = 'If'
                self.description = 'fluorescence (1 channel)'
                self.denominator = 'I0'
                self.fl.set_ylabel('fluorescence (1 channel)')
            elif self.fluo_detector == 'pips':
                self.line, = self.fl.plot([],[], label='fluorescence')
                self.linetr, = self.tr.plot([],[], label='transmission', color='tab:orange')
                self.numerator = 'If'
                self.description = 'fluorescence (PIPS)'
                self.denominator = 'I0'
            else:
                self.line, = self.fl.plot([],[], label='fluorescence')
                self.linetr, = self.tr.plot([],[], label='transmission', color='tab:orange')
                self.numerator = 'If'
                self.description = 'fluorescence (SDD)'
                self.denominator = 'I0'
            if self.fluo_detector == 'Dante':  # delete me once testing is finished!
                self.denominator = None
            self.fl.legend(loc='best', shadow=True)
            self.tr.legend(loc='best', shadow=True)


        ## fluorescence (1 channel): plot If/I0
        ##xs8 = rkvs.get('BMM:user:xs8').decode('utf-8')
        #elif self.numerator == 'Xs1':

        if self.numerator in self.fluorescence_like:
            if 'motor' in kwargs:
                if self.stack is True:
                    self.fl.set_xlabel(self.motor)
                    self.tr.set_xlabel(self.motor)
                else:
                    self.axes.set_xlabel(self.motor)
                self.figure.suptitle(f'{self.motor} alignment scan')
            else:
                if self.stack is True:
                    self.fl.set_xlabel('time (seconds)')
                    self.tr.set_xlabel('time (seconds)')
                else:
                    self.axes.set_xlabel(self.motor)
                self.figure.suptitle('time scan')
        else:
            if 'motor' in kwargs:
                self.axes.set_xlabel(self.motor)
                self.axes.set_title(f'{self.motor} alignment scan')
            else:                   # this is a time scan
                self.axes.set_xlabel('time (seconds)')
                self.axes.set_title('time scan')

    def interpret_click(self, ev):
        '''Grab location of mouse click.  Identify motor by grabbing the
        x-axis label from the canvas clicked upon.

        Stash those in Redis.
        '''
        x,y = ev.xdata, ev.ydata
        print('plucked', x, ev.canvas.figure.axes[0].get_xlabel(), ev.canvas.figure.number)
        if x is not None:
            rkvs.set('BMM:mouse_event:value', float(x))
            rkvs.set('BMM:mouse_event:motor', ev.canvas.figure.axes[0].get_xlabel())



        # kafka_config = _read_bluesky_kafka_config_file(config_file_path="/etc/bluesky/kafka.yml")
        # producer = BasicProducer(bootstrap_servers=kafka_config['bootstrap_servers'],
        #                          topic='bmm.test',
        #                          producer_config=kafka_config["runengine_producer_config"],
        #                          key='abcdef')
        # document = {'mpl_event' : 'mouse_click',
        #             'motor' : self.motor,
        #             'position' : ev.xdata, }
        # pprint.pprint(documemnt)
        # producer.produce(['bmm', document])


    def stop(self, catalog, **kwargs):
        if get_backend().lower() == 'agg':
            if 'fname' in kwargs and 'uid' in kwargs:
                fname = os.path.join(experiment_folder(catalog, kwargs["uid"]), 'snapshots', kwargs["fname"])
                self.figure.savefig(fname)
                self.logger.info(f'saved linescan figure {fname}')
                img_to_slack(fname, title=f'{self.description} vs. {self.motor}', measurement='line')

        #self.figure.show(block=False)
        self.ongoing     = False
        self.xdata       = []
        self.ydata       = []
        self.y2data      = []
        self.trdata      = []
        self.motor       = None
        self.numerator   = None
        self.denominator = 1
        self.figure      = None
        self.axes        = None
        self.line        = None
        self.line2       = None
        self.line3       = None
        self.description = None
        self.xs1, self.xs2, self.xs3, self.xs4, self.xs8 = None, None, None, None, None
        self.initial     = 0
        self.add_refl    = False

    # this helped: https://techoverflow.net/2021/08/20/how-to-autoscale-matplotlib-xy-axis-after-set_data-call/
    def add(self, **kwargs):

        if 'dcm_x' in kwargs['data']:
            return              # this is a baseline event document, dcm_roll is almost never scanned

        if 'wheel1' in kwargs['data']:
            return              # this is a baseline event document, wheel1 is not an actual gonio motor

        if self.numerator in self.fluorescence_like:
            if self.fluo_detector == '1-element SDD':
                signal = kwargs['data'][self.xs8]
            elif self.fluo_detector == 'pips':
                signal = kwargs['data']['Pips']
            elif self.fluo_detector == '4-element SDD':
                signal = (kwargs['data'][self.xs1] +
                          kwargs['data'][self.xs2] +
                          kwargs['data'][self.xs3] +
                          kwargs['data'][self.xs4])
            elif self.fluo_detector == '5-element SDD':
                signal = (kwargs['data'][self.xs1] +
                          kwargs['data'][self.xs2] +
                          kwargs['data'][self.xs3] +
                          kwargs['data'][self.xs4] +
                          kwargs['data'][self.xs8])
            elif self.fluo_detector == 'Dante':
                signal = (kwargs['data'][self.xs1] +
                          kwargs['data'][self.xs2] +
                          kwargs['data'][self.xs3] +
                          kwargs['data'][self.xs4] +
                          kwargs['data'][self.xs5] +
                          kwargs['data'][self.xs6] +
                          kwargs['data'][self.xs7])
            else:
                signal = (kwargs['data'][self.xs1] +
                          kwargs['data'][self.xs2] +
                          kwargs['data'][self.xs3] +
                          kwargs['data'][self.xs4] +
                          kwargs['data'][self.xs5] +
                          kwargs['data'][self.xs6] +
                          kwargs['data'][self.xs7])

            # if self.xs1 in kwargs['data']:  # this is a primary documemnt
            #     signal = kwargs['data'][self.xs1] + kwargs['data'][self.xs2] + kwargs['data'][self.xs3] + kwargs['data'][self.xs4]
            #     if numpy.isnan(signal):
            #         signal = 0
            #     #signal2 = kwargs['data']['La1'] + kwargs['data']['La2'] + kwargs['data']['La3'] + kwargs['data']['La4']
            # else:                           # this is a baseline document
            #     return
            # elif self.numerator == 'Ic0':
            #     signal  = kwargs['data']['I0a']
            #     signal2 = kwargs['data']['I0b']
            # elif self.numerator == 'Ic1':
            #     signal  = kwargs['data']['Ita']
            #     signal2 = kwargs['data']['Itb']
            # elif self.numerator == 'Xs1':
            #     signal  = kwargs['data'][self.xs8]
            #     signal2 = kwargs['data']['K8']
            #     signal3 = kwargs['data']['OCR']
        elif self.numerator == 'Eiger':
            signal  = kwargs['data']['dir']
            signal2 = kwargs['data']['refl']

        elif self.numerator in kwargs['data']:  # numerator will not be in baseline document
            signal = kwargs['data'][self.numerator]
        elif self.numerator == 'Mca_full':
            signal = kwargs['data']['mca_full'] / kwargs['data']['dwti_dwell_time']
        elif self.numerator == 'Mythen':
            if self.add_refl is False:
                signal = kwargs['data']['mca_full'] / kwargs['data']['dwti_dwell_time']
            else:
                signal  = kwargs['data']['dir'] / kwargs['data']['dwti_dwell_time']
                signal2 = kwargs['data']['refl'] / kwargs['data']['dwti_dwell_time']
        elif self.numerator == 'Dir':
            signal  = kwargs['data']['dir'] / kwargs['data']['dwti_dwell_time']
        elif self.numerator == 'Refl':
            signal  = kwargs['data']['refl'] / kwargs['data']['dwti_dwell_time']
        elif self.numerator == 'Diode':
            signal = kwargs['data'][self.numerator]

        elif self.numerator == 'Ic0':
            signal = kwargs['data']['I0']

        elif self.numerator in ('Struck', 'Bicron', 'Apd', 'Monitor'):
            if self.numerator in kwargs['data']:
                signal = kwargs['data'][self.numerator]
            else:
                signal = kwargs['data']['monitor']
        else:
            print(f'could not determine signal, self.numerator is {self.numerator}')
            return

        if self.motor is None:   # this is a time scan
            if kwargs['seq_num'] == 1:
                self.initial = kwargs['time']
            self.xdata.append(kwargs['time'] - self.initial)
        else:
            self.xdata.append(kwargs['data'][self.motor])

        if self.denominator is None:
            self.ydata.append(signal)
            #if self.numerator == 'Ic0' or self.numerator == 'Xs1':
            if self.fluo_detector is not None:
                self.trdata.append(kwargs['data']['It'])
            if self.fluo_detector == '1-element SDD':
                self.y2data.append(signal2)
                self.y3data.append(signal3)
            #if self.numerator == 'Eiger':
            #    self.y2data.append(signal2)
            if self.add_refl == True:
                self.y2data.append(signal2)
                
                
            # self.ydata.append(signal)
            # #if self.numerator == 'Ic0' or self.numerator == 'Xs1':
            # if self.numerator in ('Xs1', 'Xs', 'If'):  # 'Ic0q', 'Ic1'
            #     self.y2data.append(signal2)
            # if self.numerator == 'Xs1':
            #     self.y3data.append(signal3)
        else:
            self.ydata.append(signal/kwargs['data'][self.denominator])
            #if self.numerator == 'Ic0' or self.numerator == 'Xs1':
            if self.fluo_detector is not None and self.stack is True:
                self.trdata.append(kwargs['data']['It']/kwargs['data']['I0'])
            if self.fluo_detector == '1-element SDD':
                self.y2data.append(signal2/kwargs['data'][self.denominator])
                self.y3data.append(signal3/kwargs['data'][self.denominator])
        self.line.set_data(self.xdata, self.ydata)
        #if self.numerator == 'Eiger':
        #    self.line2.set_data(self.xdata, self.y2data)
        if self.numerator == 'Mythen' and self.add_refl is True:
            self.line2.set_data(self.xdata, self.y2data)
        if self.fluo_detector == '1-element SDD':
            self.line2.set_data(self.xdata, self.y2data)
            self.line3.set_data(self.xdata, self.y3data)
        if self.fluo_detector is not None and self.stack is True:
            self.linetr.set_data(self.xdata, self.trdata)
            self.fl.relim()
            self.fl.autoscale_view(True,True,True)
            self.tr.relim()
            self.tr.autoscale_view(True,True,True)
        else:
            self.axes.relim()
            self.axes.autoscale_view(True,True,True)


        #self.figure.show()      # in case the user has closed the window
        self.figure.canvas.draw()
        self.figure.canvas.flush_events()

    def close_all_lineplots(self):
        for i in self.plots:
            plt.close(i)



class XAFSScan():
    '''Plot a grid of views of the data streaming from an XAFS scan.

    Care is taken to maintain references to the matplotlib objects in
    each grid panel of the plot.

    In the event of an ion-chamber-only scan (transmission, reference, test) show a 3x1 grid:

    +----------+----------+----------+
    |          |          |          |
    |   mu(E)  |   I0     |  ref(E)  |
    |          |          |          |
    +----------+----------+----------+

    In the event of a scan with fluorescence, show a 2x2 grid:

    +----------+----------+
    |          |          |
    | trans(E) | fluo(E)  |
    |          |          |
    +----------+----------+
    |          |          |
    |    I0    | ref(E)   |
    |          |          |
    +----------+----------+

    In the event of a scan with electron yield and fluorescence, show a 3x2 grid:

    +----------+----------+----------+
    |          |          |          |
    | trans(E) | fluo(E)  |   I0     |
    |          |          |          |
    +----------+----------+----------+
    |          |          |          |
    |  ref(e)  | yield(E) |          |
    |          |          |          |
    +----------+----------+----------+

    In the event of a reflectivity scan with Pilatus/Eiger and fluorescence, show a 2x2 grid:

    +----------+----------+
    |          |          |
    | fluo(E)  |   I0     |
    |          |          |
    +----------+----------+
    |          |          |
    | diffuse  | specular |
    |          |          |
    +----------+----------+

    '''

    ongoing     = False
    energy      = []
    i0sig       = []
    iysig       = []
    trans       = []
    fluor       = []
    refer       = []
    xs1, xs2, xs3, xs4, xs5, xs6, xs7, xs8 = None, None, None, None, None, None, None, None
    mode        = None
    filename    = None
    repn        = 0
    reference_material = None
    sample      = None
    fluo_detector = None

    fig, gs = None, None
    mut, line_mut = None, None
    muf, line_muf = None, None
    i0 , line_i0  = None, None
    ref, line_ref = None, None
    iy , line_iy  = None, None
    axis_list = []

    transmission_like = ('It', 'Transmission', 'Trans')
    fluorescence_like = ('Both', 'If', 'Xs', 'Xs1', 'Fluorescence', 'Flourescence', 'Fluo', 'Flou', 'Dante')
    yield_like        = ('Iy', 'Yield')


    def start(self, **kwargs):
        '''Begin a sequence of XAFS live plots.
        '''
        self.ongoing       = True
        self.energy        = []
        self.i0sig         = []
        self.trans         = []
        self.fluor         = []
        self.refer         = []
        self.iysig         = []
        self.mode          = kwargs['mode']
        self.filename      = kwargs['filename']
        self.repetitions   = kwargs['repetitions']
        self.count         = 1
        self.sample        = kwargs['sample']
        self.with_diode    = kwargs['with_diode']
        self.fluo_detector = kwargs['fluo_detector']
        self.reference_material = kwargs['reference_material']

        ## close the plot from the last sequence
        if self.fig is not None:
            plt.close(self.fig.number)
        plt.rcParams["figure.raise_window"] = True
        self.fig = plt.figure(num='XAFS live view', tight_layout=True)
        plt.rcParams["figure.raise_window"] = False

        ## a nod at backwards compatibility, regularize mode, as of Jan 30 2025 mode should be regularized
        if self.mode in ('both', 'fluorescence', 'fluo', 'flourescence', 'flour', 'xs', 'xs1', 'xs4', 'xs7'):
            self.mode = 'fluorescence'
        if self.mode in ('yield', 'eyield', 'fluo+yield'):
            self.mode = 'yield'
        if self.mode in ('fluo+pilatus',):
            self.mode = 'pilatus'

        self.xs1 = rkvs.get('BMM:user:xs1').decode('utf-8')
        self.xs2 = rkvs.get('BMM:user:xs2').decode('utf-8')
        self.xs3 = rkvs.get('BMM:user:xs3').decode('utf-8')
        self.xs4 = rkvs.get('BMM:user:xs4').decode('utf-8')
        self.xs5 = rkvs.get('BMM:user:xs5').decode('utf-8')
        self.xs6 = rkvs.get('BMM:user:xs6').decode('utf-8')
        self.xs7 = rkvs.get('BMM:user:xs7').decode('utf-8')
        self.xs8 = rkvs.get('BMM:user:xs8').decode('utf-8')


        ## 2x2 grid if fluorescence
        if self.mode in ('fluorescence', 'dante'):
            if get_backend().lower() == 'agg':
                self.fig.set_figheight(9.5)
                self.fig.set_figwidth(11)
            else:
                self.fig.canvas.manager.window.setGeometry(2240, 1757, 1200, 1093)
            self.gs = gridspec.GridSpec(2,2)
            self.mut = self.fig.add_subplot(self.gs[0, 0])
            self.muf = self.fig.add_subplot(self.gs[0, 1])
            self.i0  = self.fig.add_subplot(self.gs[1, 0])
            self.ref = self.fig.add_subplot(self.gs[1, 1])
            self.axis_list   = [self.mut, self.muf, self.i0, self.ref]

        ## 2x2 grid if pips
        elif self.mode in ('pips'):
            if get_backend().lower() == 'agg':
                self.fig.set_figheight(9.5)
                self.fig.set_figwidth(11)
            else:
                self.fig.canvas.manager.window.setGeometry(2240, 1757, 1200, 1093)
            self.gs = gridspec.GridSpec(2,2)
            self.mut = self.fig.add_subplot(self.gs[0, 0])
            self.muf = self.fig.add_subplot(self.gs[0, 1])
            self.i0  = self.fig.add_subplot(self.gs[1, 0])
            self.ref = self.fig.add_subplot(self.gs[1, 1])
            self.axis_list   = [self.mut, self.muf, self.i0, self.ref]

        ## 3x2 grid for yield
        elif self.mode == 'yield':
            if get_backend().lower() == 'agg':
                self.fig.set_figheight(9.5)
                self.fig.set_figwidth(15)
            else:
                self.fig.canvas.manager.window.setGeometry(1800, 1726, 1600, 1093)
            self.gs = gridspec.GridSpec(2,3)
            self.mut = self.fig.add_subplot(self.gs[0, 0])
            self.muf = self.fig.add_subplot(self.gs[0, 1])
            self.i0  = self.fig.add_subplot(self.gs[0, 2])
            self.ref = self.fig.add_subplot(self.gs[1, 0])
            self.iy  = self.fig.add_subplot(self.gs[1, 1])
            self.axis_list   = [self.mut, self.muf, self.i0, self.ref, self.iy]

        ## 2x2 grid if pilatus or eiger
        elif self.mode in ('pilatus', 'eiger'):
            if get_backend().lower() == 'agg':
                self.fig.set_figheight(9.5)
                self.fig.set_figwidth(6.5)
            else:
                self.fig.canvas.manager.window.setGeometry(2240, 1757, 1200, 1093)
            self.gs = gridspec.GridSpec(2,2)
            self.muf = self.fig.add_subplot(self.gs[0, 0])
            self.i0  = self.fig.add_subplot(self.gs[0, 1])
            self.ref = self.fig.add_subplot(self.gs[1, 0])
            self.iy  = self.fig.add_subplot(self.gs[1, 1])
            self.axis_list   = [self.muf, self.i0, self.ref, self.iy]

        ## 3x1 grid if no fluorescence (transmission, reference, test)
        else:
            if get_backend().lower() == 'agg':
                self.fig.set_figwidth(16.5)
            else:
                self.fig.canvas.manager.window.setGeometry(1640, 2259, 1800, 624)
            self.gs = gridspec.GridSpec(1,3)
            self.mut = self.fig.add_subplot(self.gs[0, 0])
            self.i0  = self.fig.add_subplot(self.gs[0, 1])
            self.ref = self.fig.add_subplot(self.gs[0, 2])
            self.axis_list   = [self.mut, self.i0, self.ref]
        self.fig.suptitle(f'{self.filename}: scan {self.count} of {self.repetitions}')


        ## start lines and set axis labels

        ## every plot type uses mu_t and i0
        if self.mode not in ('pilatus', 'eiger'):
            self.mut.set_ylabel(r'transmission $\mu(E)$')
            self.mut.set_xlabel('energy (eV)')
            self.mut.set_title(f'data: {self.sample}')

        self.i0.set_ylabel('I0 (nanoamps)')
        self.i0.set_xlabel('energy (eV)')
        self.i0.set_title('I0')

        ## all plot types except transmission and reference need mu_f
        if self.mode in ('fluorescence', 'yield', 'pips', 'pilatus', 'eiger', 'dante'):
            self.muf.set_ylabel(rf'fluorescence $\mu(E)$  ({self.fluo_detector})')
            self.muf.set_xlabel('energy (eV)')
            self.muf.set_title(f'data: {self.sample}')

        ## all plot types except pilatus/eiger need reference
        if self.mode in ('transmission', 'fluorescence', 'yield', 'dante', 'reference'):
            self.ref.set_ylabel(r'reference $\mu(E)$')
            self.ref.set_xlabel('energy (eV)')
            self.ref.set_title(f'reference: {self.reference_material}')
        elif self.mode in ('pilatus', 'eiger'):  # pilatus/eiger plot re-purposes ref for diffuse
            self.ref.set_ylabel('diffuse intensity')
            self.ref.set_xlabel('energy (eV)')
            self.ref.set_title('diffuse scattering')


        ## yield needs the iy signal
        if self.mode == 'yield':
            self.iy.set_ylabel(r'electron yield $\mu(E)$')
            self.iy.set_xlabel('energy (eV)')
            self.iy.set_title('electron yield')
        elif self.mode in ('pilatus', 'eiger'):  # pilatus plot re-purposes iy for specular
            self.iy.set_ylabel('specular intensity')
            self.iy.set_xlabel('energy (eV)')
            self.iy.set_title('specular scattering')

        ## common appearance
        for ax in self.axis_list:
            ax.grid(which='major', axis='both')
            ax.set_facecolor((0.95, 0.95, 0.95))




    def Next(self, **kwargs):
        '''Initialize data arrays and plotting lines for next scan.
        '''
        self.count = kwargs['count']
        self.fig.suptitle(f'{self.filename}: scan {self.count} of {self.repetitions}')
        self.energy      = []
        self.i0sig       = []
        self.trans       = []
        self.fluor       = []
        self.refer       = []
        self.iysig       = []
        if self.mode not in ('pilatus', 'eiger'):
            self.line_mut,   = self.mut.plot([],[], label=f'scan {self.count}')
        self.line_i0,    = self.i0.plot([],[],  label=f'scan {self.count}')
        self.line_ref,   = self.ref.plot([],[], label=f'scan {self.count}')
        if self.mode in ('fluorescence', 'yield', 'pips', 'pilatus', 'dante'):
            self.line_muf, = self.muf.plot([],[], label=f'scan {self.count}')
        if self.mode in ('yield', 'pilatus', 'eiger'):
            self.line_iy,  = self.iy.plot([],[], label=f'scan {self.count}')
        for ax in self.axis_list:
            if self.count < 10:
                ax.legend(loc='best', shadow=True)
            else:
                ax.legend.remove()

    def stop(self, catalog, **kwargs):
        '''Done with a sequence of XAFS live plots.
        '''
        filename = kwargs['filename']
        #self.figure.show(block=False)
        self.ongoing     = False
        # self.xdata       = []
        # self.ydata       = []
        # self.motor       = None
        # self.numerator   = None
        # self.denominator = 1
        # self.figure      = None
        # self.axes        = None
        # self.line        = None
        # self.description = None
        # self.xs1, self.xs2, self.xs3, self.xs4, xs8 = None, None, None, None, None
        # self.initial     = 0
        if get_backend().lower() == 'agg':
            if filename is not None:
                uid = kwargs['uid']
                ## dossier should have already been written, thus the
                ## sequence number (i.e. the number of times a
                ## sequence of repetitions using the same file) should
                ## already be known.  This will align the sequence
                ## numbering of the live plot and triplot images with
                ## the sequence numbering of the dossier itself
                seqnumber = rkvs.get('BMM:dossier:seqnumber').decode('utf-8')
                if seqnumber is not None:
                    try:
                        filename = filename.replace('.png', f'_{int(seqnumber):02d}.png')
                    except:
                        filename = filename.replace('.png', '_01.png')
                    fname = os.path.join(experiment_folder(catalog, uid), filename)
                self.fig.savefig(fname)
                
                self.logger.info(f'saved XAFS sequence figure {fname}')
                img_to_slack(fname, title=self.sample, measurement='xafs')



    def add(self, **kwargs):
        '''Add the most recent event to the current XAFS live plot.
        '''
        #print(f'{kwargs=}')

        if 'dcm_energy' not in kwargs['data']:
            return              # this is a baseline event document

        ## primary event document, append to data arrays
        self.energy.append(kwargs['data']['dcm_energy'])
        self.i0sig.append(kwargs['data']['I0']/kwargs['data']['dwti_dwell_time'])  # this should be the same number as cadashboard....
        self.trans.append(numpy.log(abs(kwargs['data']['I0']/kwargs['data']['It'])))
        ## push the updated data arrays to the various lines
        self.line_i0.set_data(self.energy, self.i0sig)
        if self.mode not in ('pilatus', 'eiger'):
            self.line_mut.set_data(self.energy, self.trans)


        if self.mode in ('transmission', 'fluorescence', 'yield', 'pips', 'dante', 'reference'):
            self.refer.append(numpy.log(abs(kwargs['data']['It']/kwargs['data']['Ir'])))

        if self.mode in ('pilatus', 'eiger'):  # re-purpose refer and iysig
            self.refer.append(kwargs['data']['diffuse']/kwargs['data']['I0'])
            if self.with_diode is True:
                self.iysig.append(kwargs['data']['Diode']/kwargs['data']['I0'])
            else:
                self.iysig.append(kwargs['data']['specular']/kwargs['data']['I0'])
            self.line_iy.set_data(self.energy, self.iysig)

        if self.mode == 'yield':
            self.iysig.append(kwargs['data']['Iy']/kwargs['data']['I0'])
            self.line_iy.set_data(self.energy, self.iysig)



        self.line_ref.set_data(self.energy, self.refer)


        ## and do all that for the fluorescence spectrum if it is being plotted.
        if self.mode in ('fluorescence', 'yield', 'pips', 'pilatus', 'eiger', 'dante'):
            if self.fluo_detector == '1-element SDD':
                self.fluor.append( kwargs['data'][self.xs8] / kwargs['data']['I0'] )
            elif self.fluo_detector == 'pips':
                self.fluor.append( kwargs['data']['Pips'] / kwargs['data']['I0'] )
            elif self.fluo_detector == '4-element SDD':
                self.fluor.append( (kwargs['data'][self.xs1] +
                                    kwargs['data'][self.xs2] +
                                    kwargs['data'][self.xs3] +
                                    kwargs['data'][self.xs4]   ) / kwargs['data']['I0'])
            elif self.fluo_detector == '5-element SDD':
                self.fluor.append( (kwargs['data'][self.xs1] +
                                    kwargs['data'][self.xs2] +
                                    kwargs['data'][self.xs3] +
                                    kwargs['data'][self.xs4] +
                                    kwargs['data'][self.xs8]   ) / kwargs['data']['I0'])
            elif self.fluo_detector == 'dante':
                self.fluor.append( (kwargs['data'][self.xs1] +
                                    kwargs['data'][self.xs2] +
                                    kwargs['data'][self.xs3] +
                                    kwargs['data'][self.xs4] +
                                    kwargs['data'][self.xs5] +
                                    kwargs['data'][self.xs6] +
                                    kwargs['data'][self.xs7]   ) / kwargs['data']['I0'])
            else:               # 7-element SDD
                self.fluor.append( (kwargs['data'][self.xs1] +
                                    kwargs['data'][self.xs2] +
                                    kwargs['data'][self.xs3] +
                                    kwargs['data'][self.xs4] +
                                    kwargs['data'][self.xs5] +
                                    kwargs['data'][self.xs6] +
                                    kwargs['data'][self.xs7]   ) / kwargs['data']['I0'])
            self.line_muf.set_data(self.energy, self.fluor)
        #if self.mode in ('eyield'):
        #    self.fluor.append( kwargs['data']['Iy'] / kwargs['data']['I0'] )
        #    self.line_muf.set_data(self.energy, self.fluor)

        ## rescale everything
        for ax in self.axis_list:
            ax.relim()
            ax.autoscale_view(True,True,True)
        #self.fig.show()         # in case the user has closed the window
        ## redraw and flush the canvas
        ## Tom's explanation for how to do multiple plots: https://stackoverflow.com/a/31686953
        self.fig.canvas.draw()
        self.fig.canvas.flush_events()


xspress3_channels=(
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA1:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA2:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA3:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA4:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA5:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA6:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA7:ArrayData", name=''),
    EpicsSignal("XF:06BM-ES{Xsp:1}:MCA8:ArrayData", name='')
)

class XRF():
    '''Manage the plotting of an XRF spectrum

    This:

         uid = RE(count([xs], 1))
         kafka_message({'xrf': True, 'uid': uid})

    will plot an XRF spectrum to screen.

    parameters
    ==========
    xrf : 'plot'
      flag to Kafka consumer that an XRF spectrum is to be plotted
    uid : str
      UID string from the XRF measurement
    add : bool
      True to add the sum of channels, false to overplot all channels
    only : int
      Channel number to plot
    filename : str
      fully resolved path and filename for output PNG image
    post : bool
      True means to post the saved image file to Slack

    '''

    def __init__(self, *args, **kwargs):
        self.allrois = None
        self.reset_rois()

    def reset_rois(self):
        startup_dir = profile_configuration['services']['startup']
        with open(os.path.join(startup_dir, 'rois.json'), 'r') as fl:
            js = fl.read()
        self.allrois = json.loads(js)
        print('Set ROI values')


    def plot(self, catalog, **kwargs):
        uid      = None
        add      = True
        only     = None
        filename = None
        post     = False
        show_roi = True

        uid  = kwargs['uid']
        if 'add'      in kwargs: add      = kwargs['add']
        if 'only'     in kwargs: only     = kwargs['only']
        if 'filename' in kwargs: filename = kwargs['filename']
        if 'post'     in kwargs: post     = kwargs['post']
        if 'show_roi' in kwargs: show_roi = kwargs['show_roi']

        start, count = None, 0
        while start is None:
            try:
                start = catalog[uid].metadata['start']
            except:
                pass
            if start is not None:
                break
            count += 1
            if count > 6:
                return
            this_pause = 0.1 * 2**count
            print(f"getting record for XRF plot {count = }, {this_pause = }", flush=True)
            time.sleep(this_pause)


        
        self.title = ''
        self.figure = plt.figure()
        self.axes = self.figure.add_subplot(111)
        self.axes.set_facecolor((0.95, 0.95, 0.95))
        self.axes.set_xlabel('Energy (eV)')
        title = 'counts'
        if 'XDI' in start:
            if 'Sample' in start['XDI'] and 'name' in start['XDI']['Sample']:
                title = start['XDI']['Sample']['name']
                this_energy = start['XDI']['_pccenergy']
                self.title = f"{title}, incident energy={this_energy}"
                self.axes.set_title(self.title)
        self.axes.grid(which='major', axis='both')

        s = []
        nelem = 4
        channels = tuple(range(0, 4))
        if '1-element SDD' in start['detectors']:
            nelem = 1
            channels = (1, )
            only = 1
        elif '4-element SDD' in start['detectors']:
            nelem = 4
            channels = tuple(range(0, 4))
        elif '5-element SDD' in start['detectors']:
            nelem = 5
            channels = (0,1,2,3,7)
        elif '7-element SDD' in start['detectors']:
            nelem = 7
            channels = tuple(range(0, 7))
        elif 'dante-1' in start['detectors']:
            nelem = 7
            channels = tuple(range(1, 8))

        isok, count = False, 0
        while isok is False:
            try:
                if catalog.is_sql is True:
                    datatable = catalog[uid].primary.read()  # [f'{nelem}-element SDD_channel01_xrf']
                else:
                    datatable = catalog[uid].primary['data']
                    
                isok = True
            except:
                count += 1
                if count >= 6:
                    return
                print(f'wating for XRF data to be available, attempt {count}, sleeping for {0.5*2**count}')
                time.sleep(0.5*2**count)
                

        if nelem == 1:
            s.append(numpy.array(datatable['1-element SDD_channel08_xrf'])[0])  #  note channel number!
            only = 1
            add = False
        elif 'dante-1' in start['detectors']:
            for i in channels:
                s.append(catalog[uid].primary[f'dante-1_image'].read()[0])  # this is not correct
        else:                   # this is inefficient
            for i in channels:
                print(f'reading {nelem}-element SDD_channel0{i+1}_xrf')
                s.append(numpy.array(datatable[f'{nelem}-element SDD_channel0{i+1}_xrf'][0]))
                #                          compress the (1,4096) array to 1D (4096) -----------^

                
        e = numpy.arange(0, len(s[0])) * 10

        if only is not None and only in channels:
            plt.plot(e, s[only-1], label=f'channel {only}')
        elif add is True and nelem > 1:
            ss = numpy.zeros((len(s[0])))
            for i in channels:
                ss = ss + s[i-1]
            plt.plot(e, ss, label=f'sum of {nelem} channels')
        else:
            for i,c in enumerate(channels):
                plt.plot(e, s[i], label=f'channel {i+1}')

        if 'XDI' in start:
            if 'Element' in start['XDI']:
                if 'symbol' in start['XDI']['Element'] and 'edge' in start['XDI']['Element']:
                    el = start['XDI']['Element']['symbol']
                    ed = start['XDI']['Element']['edge']
                    z = Z_number(el)
                    if ed.lower() == 'k':
                        label = f'{el} Kα ROI'
                        eline = (2*xraylib.LineEnergy(z, xraylib.KL3_LINE) + xraylib.LineEnergy(z, xraylib.KL2_LINE))*1000/3
                    elif ed.lower() == 'l3':
                        label = f'{el} Lα ROI'
                        eline = xraylib.LineEnergy(z, xraylib.L3M5_LINE)*1000
                    elif ed.lower() == 'l2':
                        label = f'{el} Kβ1 ROI'
                        eline = xraylib.LineEnergy(z, xraylib.L2M4_LINE)*1000
                    elif ed.lower() == 'l1':
                        label = f'{el} Kβ3 ROI'
                        eline = xraylib.LineEnergy(z, xraylib.L1M3_LINE)*1000

                    roicolor = '#aaaaaa77'
                    self.axes.axvline(x=eline, color=roicolor, linewidth=1, label=label)

                    ## highlight the ROI
                    if show_roi is True:
                        lower = self.allrois[el][ed.lower()]['low']  * 10
                        upper = self.allrois[el][ed.lower()]['high'] * 10
                        axis = plt.gca()
                        ymin, ymax = axis.get_ylim()
                        axis.add_patch(Rectangle((lower,ymin), upper-lower, ymax-ymin, facecolor=roicolor))

                upperlimit = float(start['XDI']["_pccenergy"]) + 500
                self.axes.set_xlim(2500, upperlimit)
        else:
            self.axes.set_xlim(2500, 20000)
        self.axes.legend(loc='best', shadow=True)

        if get_backend().lower() == 'agg':
            if filename is not None:
                fname = os.path.join(experiment_folder(catalog, uid), 'XRF', filename)
                self.figure.savefig(fname)
                self.logger.info(f'saved XRF figure {fname}')
                if post is True:
                    img_to_slack(fname, title=self.title, measurement='xrf')


    def quickplot(self, add=True, only=None, energy=7112, el='Fe', ed='K', roi_min=626, roi_size=32):
        sdd_primary = profile_configuration['sdd']['primary']
        try:
            if 'XRF Spectrum' in plt.gcf().axes[0].get_title():
                plt.gcf()
                plt.clf()
            else:
                plt.figure()
        except:
            plt.gcf()
        plt.xlabel('Energy  (eV)')
        plt.ylabel('counts')
        plt.grid(which='major', axis='both')
        plt.xlim(2500, round(energy, -2)+500)
        plt.title(f'XRF Spectrum {el} {ed}, incident energy={energy:.1f}')
        
        s = list()
        if sdd_primary == 5:
            for ichann in (0,1,2,3,7):
                s.append(xspress3_channels[ichann].get())
        else:
            for ichann in range(1,sdd_primary+1):
                s.append(xspress3_channels[ichann].get())
        e = numpy.arange(0, len(s[0])) * 10
        if only is not None and only in range(1, sdd_primary+1):
            plt.plot(e, xspress3_channels[only].get(), label=f'channel {only}')
        elif add is True:
            plt.plot(e, sum(s), label=f'sum of {sdd_primary} channels')
        else:
            for i, sig in enumerate(s):
                plt.plot(e, sig, label=f'channel {i+1}')
        z = Z_number(el)
        roicolor = '#cccc2277'
        if ed.lower() == 'k':
            label = f'{el} Kα ROI'
            ke = (2*xraylib.LineEnergy(z, xraylib.KL3_LINE) + xraylib.LineEnergy(z, xraylib.KL2_LINE))*1000/3
            plt.axvline(x = ke/1.0016,  color = roicolor, linewidth=1, label=label)

        elif ed.lower() == 'l3':
            label = f'{el} Lα ROI'
            plt.axvline(x = xraylib.LineEnergy(z, xraylib.L3M5_LINE)*1000, color = roicolor, linewidth=1, label=label)
        elif ed.lower() == 'l2':
            label = f'{el} Kβ1 ROI'
            plt.axvline(x = xraylib.LineEnergy(z, xraylib.L2M4_LINE)*1000, color = roicolor, linewidth=1, label=label)
        elif ed.lower() == 'l1':
            label = f'{el} Kβ3 ROI'
            plt.axvline(x = xraylib.LineEnergy(z, xraylib.L1M3_LINE)*1000, color = roicolor, linewidth=1, label=label)

        ## highlight the ROI
        lower = roi_min
        upper = lower + roi_size
        axis = plt.gca()
        axis.set_facecolor((0.95, 0.95, 0.95))
        ymin, ymax = axis.get_ylim()
        axis.add_patch(Rectangle((lower,ymin), upper-lower, ymax, facecolor=roicolor))

        plt.legend()
        
        

    def to_xdi(self, catalog=None, uid=None, filename=None):
        '''Write an XDI-style file with bin energy in the first column and the
        waveform of each of the channels in the other columns.

        '''
        if get_backend().lower() != 'agg':
            return()
        xdi = None
        if 'XDI' in catalog[uid].metadata["start"]:
            xdi = catalog[uid].metadata["start"]["XDI"]
        fname = os.path.join(experiment_folder(catalog, uid), 'XRF', filename)
        handle = open(fname, 'w')
        handle.write(f'# XDI/1.0 BlueSky/{bluesky_version}\n')
        handle.write(f'# Beamline.name: BMM (06BM) -- Beamline for Materials Measurement\n')
        handle.write(f'# Beamline.xray_source: NSLS-II three-pole wiggler\n')
        handle.write(f'# Beamline.collimation: paraboloid mirror, 5 nm Rh on 30 nm Pt\n')
        if xdi is not None:
            if 'Beamline' in catalog[uid].metadata['start']['XDI']:
                handle.write(f'# Beamline.focusing: {xdi["Beamline"]["focusing"]}\n')
                handle.write(f'# Beamline.harmonic_rejection: {xdi["Beamline"]["harmonic_rejection"]}\n')
                handle.write(f'# Beamline.energy: {xdi["_pccenergy"]}\n')
        handle.write(f'# Detector.fluorescence: SII Vortex ME4 (4-element silicon drift)\n')
        if xdi is not None:
            if 'Sample' in catalog[uid].metadata['start']['XDI']:
                handle.write(f'# Sample.name: {xdi["Sample"]["name"]}\n')
                handle.write(f'# Sample.prep: {xdi["Sample"]["prep"]}\n')
        start = datetime.datetime.fromtimestamp(catalog[uid].metadata['start']['time']).strftime('%A, %B %d, %Y %I:%M %p')
        #end   = datetime.datetime.fromtimestamp(catalog[uid].metadata['stop']['time']).strftime('%A, %B %d, %Y %I:%M %p')
        handle.write(f'# Scan.time: {start}\n')
        #handle.write(f'# Scan.stop: {end}\n')
        handle.write(f'# Scan.uid: {uid}\n')
        hdf5files = file_resource(catalog, uid)
        handle.write(f'# Scan.hdf5file: {hdf5files[0]}\n')
        handle.write(f'# Facility.name: NSLS-II\n')
        if xdi is not None:
            if 'Facility' in catalog[uid].metadata['start']['XDI']:
                handle.write(f'# Facility.energy: {xdi["Facility"]["energy"]}\n')
                handle.write(f'# Facility.cycle: {xdi["Facility"]["cycle"]}\n')
                handle.write(f'# Facility.GUP: {xdi["Facility"]["GUP"]}\n')
                handle.write(f'# Facility.SAF: {xdi["Facility"]["SAF"]}\n')
        handle.write('# Column.1: energy eV\n')

        column_list, channel_list = [], []
        if '1-element SDD' in catalog[uid].metadata['start']['detectors']:
            channels = (7, )
            nchan = 1
            #column_list.append('MCA8')
        elif '4-element SDD' in catalog[uid].metadata['start']['detectors']:
            channels = tuple(range(0, 3))
            nchan = 4
        elif '5-element SDD' in catalog[uid].metadata['start']['detectors']:
            channels = (0,1,2,3,7)
            nchan = 5
        elif '7-element SDD' in catalog[uid].metadata['start']['detectors']:
            channels = tuple(range(0, 7))
            nchan = 7
        elif 'dante-1' in catalog[uid].metadata['start']['detectors']:
            nchan = 7

        for c in channels:
            handle.write(f'# Column.{c+1}: MCA{c+1} counts\n')
            if nchan > 1:
                column_list.append(f'MCA{c+1}')
                channel_list.append(f'{nchan}-element SDD_channel0{c+1}_xrf')

        handle.write('# //////////////////////////////////////////////////////////\n')
        if xdi is not None and "_comment" in xdi:
            for l in xdi["_comment"]:
                handle.write(f'# {l}\n')
        else:
            handle.write('# \n')
        handle.write('# ----------------------------------------------------------\n')
        handle.write('# energy ')

        ## data table
        if catalog.is_sql is True:
            xa = catalog[uid].primary.read(column_list)
            s = xa.to_pandas()
        else:
            dc = catalog[uid].primary['data']
            s = pandas.DataFrame()
            for i,col in enumerate(channel_list):
                #print(col, flush=True)
                s[column_list[i]] = numpy.array(numpy.array(dc[col])[0])

        #s = []
        # if nchan == 1:
        #     s.append(catalog[uid].primary['1-element SDD_channel08_xrf'].read()[0])  #  note channel number!
        #     datatable = numpy.array([s,])
        # elif 'dante-1' in catalog[uid].metadata['start']['detectors']:
        #     s.append(catalog[uid].primary['dante-1_image'].read()[0][0])  #  note channel number!  works?
        #     datatable = numpy.array([s,])
        # else:
        #     #for i in range(1, nchan+1):
        #     #    s.append(catalog[uid].primary[f'{nchan}-element SDD_channel0{i}_xrf'].read()[0])
        #     datatable = numpy.vstack(s)

        #e=numpy.arange(0, len(s[0])) * 10
        #ndt=numpy.vstack(datatable)
        #b=pandas.DataFrame(ndt.transpose(), index=e, columns=column_list)
        handle.write(s.to_csv(sep=' '))

        handle.flush()
        handle.close()
        print('wrote XRF spectra to %s' % fname)

class AreaScan():
    '''Manage the live plot for a motor scan or a time scan.
    '''

    ongoing     = False
    xdata       = []
    ydata       = []
    cdata       = []
    count       = 0

    detector    = None
    element     = 'H'

    figure      = None
    axes        = None
    area        = None

    description = None
    xs1, xs2, xs3, xs4, xs8 = None, None, None, None, None
    plots       = []

    slow_motor  = None
    slow_start  = -1
    slow_steps  = 3
    slow_stop   = 1
    slow_initial = 0

    fast_motor  = None
    fast_start  = -1
    fast_steps  = 3
    fast_stop   = 1
    fast_initial = 0

    def start(self, **kwargs):
        #if self.figure is not None:
        #    plt.close(self.figure.number)
        self.ongoing = True
        self.xdata = []
        self.ydata = []

        self.slow_motor   = kwargs['slow_motor']
        self.slow_start   = kwargs['slow_start']
        self.slow_stop    = kwargs['slow_stop']
        self.slow_steps   = kwargs['slow_steps']
        self.slow_initial = kwargs['slow_initial']

        self.fast_motor   = kwargs['fast_motor']
        self.fast_start   = kwargs['fast_start']
        self.fast_stop    = kwargs['fast_stop']
        self.fast_steps   = kwargs['fast_steps']
        self.fast_initial = kwargs['fast_initial']

        self.energy       = kwargs['energy']
        self.element      = kwargs['element']

        self.slow = self.slow_initial + numpy.linspace(self.slow_start, self.slow_stop, self.slow_steps)
        self.fast = self.fast_initial + numpy.linspace(self.fast_start, self.fast_stop, self.fast_steps)


        self.detector     = kwargs['detector']
        self.cdata        = numpy.zeros(self.fast_steps * self.slow_steps)
        self.count        = 0

        self.figure = plt.figure()
        if self.fast_motor is not None:
            cid = self.figure.canvas.mpl_connect('button_press_event', self.interpret_click)


        self.plots.append(self.figure.number)
        self.axes = self.figure.add_subplot(111)
        self.axes.set_facecolor((0.95, 0.95, 0.95))
        self.im = self.axes.pcolormesh(self.fast, self.slow, self.cdata.reshape(self.slow_steps, self.fast_steps), cmap=plt.cm.viridis)
        self.figure.gca().invert_yaxis()  # plot an xafs_x/xafs_y plot upright
        self.cb = self.figure.colorbar(self.im)

        if self.fast_motor in ('chi', 'phi'):
            self.axes.set_xlabel(f'fast axis ({self.fast_motor}) position (deg)')
        else:
            self.axes.set_xlabel(f'fast axis ({self.fast_motor}) position (mm)')
        if self.fast_motor in ('chi', 'phi'):
            self.axes.set_ylabel(f'slow axis ({self.slow_motor}) position (deg)')
        else:            
            self.axes.set_ylabel(f'slow axis ({self.slow_motor}) position (mm)')
        self.axes.set_title(f'{self.detector}   Energy = {self.energy:.1f}')


        self.xs1 = rkvs.get('BMM:user:xs1').decode('utf-8')
        self.xs2 = rkvs.get('BMM:user:xs2').decode('utf-8')
        self.xs3 = rkvs.get('BMM:user:xs3').decode('utf-8')
        self.xs4 = rkvs.get('BMM:user:xs4').decode('utf-8')
        self.xs8 = rkvs.get('BMM:user:xs8').decode('utf-8')

    def interpret_click(self, ev):
        '''Grab location of mouse click.  Identify motor by grabbing the
        x-axis label from the canvas clicked upon.

        Stash those in Redis.
        '''
        x,y = ev.xdata, ev.ydata
        print(x, ev.canvas.figure.axes[0].get_xlabel(), ev.canvas.figure.number)
        print(y, ev.canvas.figure.axes[0].get_ylabel(), ev.canvas.figure.number)
        rkvs.set('BMM:mouse_event:value', float(x))
        rkvs.set('BMM:mouse_event:motor', ev.canvas.figure.axes[0].get_xlabel())
        rkvs.set('BMM:mouse_event:value2', float(y))
        rkvs.set('BMM:mouse_event:motor2', ev.canvas.figure.axes[0].get_ylabel())

    def stop(self, catalog, **kwargs):
        if get_backend().lower() == 'agg':
            if 'filename' in kwargs and kwargs['filename'] is not None and kwargs['filename'] != '':
                fname = os.path.join(experiment_folder(catalog, kwargs["uid"]), 'maps', kwargs["filename"])
                self.figure.savefig(fname)
                self.logger.info(f'saved areascan figure {fname}')
                img_to_slack(fname, title=f'{self.detector}   Energy = {self.energy:.1f}', measurement='raster')

        self.ongoing     = False
        self.xdata       = []
        self.ydata       = []
        self.y2data      = []
        self.motor       = None
        self.element     = 'H'
        self.figure      = None
        self.axes        = None
        self.line        = None
        self.line2       = None
        self.line3       = None
        self.description = None
        self.xs1, self.xs2, self.xs3, self.xs4, self.xs8 = None, None, None, None, None
        self.initial     = 0


    def add(self, **kwargs):

        if 'dcm_roll' in kwargs['data']:
            return              # this is a baseline event document, dcm_roll is almost never scanned

        if self.detector == 'noisy_det':
            signal  = kwargs['data']['noisy_det']
        elif self.detector == 'I0':
            signal  = kwargs['data']['I0']
        elif self.detector == 'It':
            signal  = kwargs['data']['It'] / kwargs['data']['I0']
        elif self.detector == 'Iy':
            signal  = kwargs['data']['Iy'] / kwargs['data']['I0']
        elif self.detector == 'Ir':
            signal  = kwargs['data']['Ir'] / kwargs['data']['It']
        elif self.detector == 'Xs1':
            signal  = kwargs['data'][f'{self.element}8'] / kwargs['data']['I0']
        elif self.detector == 'Xs':
            signal  = (kwargs['data'][f'{self.element}1']+kwargs['data'][f'{self.element}2']+kwargs['data'][f'{self.element}3']+kwargs['data'][f'{self.element}4']) / kwargs['data']['I0']
        elif self.detector == 'Eiger':
            signal = kwargs['data']['full']
            

        self.cdata[self.count] = signal
        self.axes.pcolormesh(self.fast, self.slow, self.cdata.reshape(self.slow_steps, self.fast_steps), cmap=plt.cm.viridis)
        self.im.set_clim(self.cdata.min(), self.cdata.max())
        self.count += 1



class XRR():
    '''Manage an XRR scan.

    This is two panel plot. 

    Left: Mythen vs. eta -- a sequence of curvy stripes plotted on
    linear scale that reset whenever attenuation or integration time
    changes

    Right: XRR vs. eta -- plotted on log scale, essentially the
    reduced data
    
    '''
    ongoing = False
    xdata = []
    rawdata = []
    xrrdata = []
    motor = 'eta'
    detatcor = 'mythen'
    title = 'eta/delta v. Mythen'

    mythen_channels = 1280
    mythen_pixel_size = 0.05 # mm
    
    def start(self, **kwargs):
        #if self.figure is not None:
        #    plt.close(self.figure.number)
        self.ongoing = True
        self.xdata = []
        self.dirdata = []
        self.refldata = []
        self.maxcdata = []
        self.xrrdata = []
        self.xrrdata_plus = []
        self.xrrdata_minus = []
        print(kwargs)
        if 'motor'    in kwargs: self.motor    = kwargs['motor']
        if 'detector' in kwargs: self.detector = kwargs['detector']
        if 'title'    in kwargs: self.title    = kwargs['title']

        self.figure = plt.figure()
        cid = self.figure.canvas.mpl_connect('button_press_event', self.interpret_click)

        if get_backend().lower() == 'agg':
            self.figure.set_figheight(5)
            self.figure.set_figwidth(15)
        else:
            self.figure.canvas.manager.window.setGeometry(1800, 2274, 1600, 545)
        self.gs = gridspec.GridSpec(1,2)
        self.raw = self.figure.add_subplot(self.gs[0, 0])
        self.xrr = self.figure.add_subplot(self.gs[0, 1])
        self.axis_list   = [self.raw, self.xrr]

        self.figure.suptitle(f'XRR: {self.title}')


        self.raw.grid(which='major', axis='both')
        self.raw.set_facecolor((0.95, 0.95, 0.95))
        self.raw.set_ylabel('Mythen')
        self.raw.set_xlabel(self.motor)

        self.xrr.grid(which='major', axis='both')
        self.xrr.set_facecolor((0.95, 0.95, 0.95))
        self.xrr.set_ylabel('XRR')
        self.xrr.set_yscale('log')
        self.xrr.set_xlabel(self.motor)

        self.linedir,  = self.raw.plot([],[], 'o', label='dir counts',  markersize=4)
        self.linerefl, = self.raw.plot([],[], '^', label='refl counts', markersize=4)
        self.linemaxc, = self.raw.plot([],[], label='max count')
        self.linexrr,  = self.xrr.plot([],[], label='XRR')
        self.fb        = self.xrr.fill_between([], [], [], color='c', alpha=0.3)

        self.raw.legend(loc='best', shadow=True)
        self.xrr.legend(loc='best', shadow=True)
        
        # self.linedir.set_label('dir counts')
        # self.linerefl.set_label('refl counts')
        # self.linemaxc.set_label('max count')
        
    def interpret_click(self, ev):
        '''Grab location of mouse click.  Identify motor by grabbing the
        x-axis label from the canvas clicked upon.

        Stash those in Redis.
        '''
        x,y = ev.xdata, ev.ydata
        print('plucked', x, ev.canvas.figure.axes[0].get_xlabel(), ev.canvas.figure.number)
        if x is not None:
            rkvs.set('BMM:mouse_event:value', float(x))
            rkvs.set('BMM:mouse_event:motor', ev.canvas.figure.axes[0].get_xlabel())



    def stop(self, catalog, **kwargs):
        if get_backend().lower() == 'agg':
            if kwargs["uid"] != '':
                if 'filename' in kwargs and kwargs['filename'] is not None and kwargs['filename'] != '':
                    folder = os.path.join(experiment_folder(catalog, kwargs["uid"]), 'pictures')
                    if os.path.isdir(folder) is False:
                        os.mkdir(folder)
                    fname = os.path.join(folder, kwargs["filename"])
                    self.figure.savefig(fname)
                    self.logger.info(f'saved XRR figure {fname}')
                    img_to_slack(fname, title=f'XRR: {self.title}', measurement='XRR')

        self.ongoing  = False
        self.xdata    = []
        self.dirdata  = []
        self.refldata = []
        self.maxcdata = []
        self.xrrdata  = []
        self.y2data   = []
        self.motor    = 'eta'
        self.detector = 'mythen'
        self.title    = 'eta/delta v. Mythen'
        self.figure   = None
        self.axes     = None
        self.linedir  = None
        self.linerefl = None
        self.linemaxc = None
        self.linexrr  = None
        self.line2    = None
        
    def add(self, **kwargs):

        if 'wheel1' in kwargs['data']:
            return              # this is a baseline event document, wheel1 is not part of an XRR scan

        self.xdata.append(kwargs['data'][self.motor])
        self.dirdata.append(kwargs['data']['dir'])
        self.refldata.append(kwargs['data']['refl'])
        self.maxcdata.append(kwargs['data']['max_counts'])

        if kwargs['data']['max_counts'] > 120000:
            self.raw.set_facecolor('#ffe7e7')  # pale red
            
        i = int(kwargs['data']['attenuator_attenuation'])
        factor = KNOWN_ATTENUATION[i]
        #rando = 0 # 5000 * numpy.random.rand()
        self.xrrdata.append(factor * (kwargs['data']['refl'] / kwargs['data']['monitor']) / kwargs['data']['dwti_dwell_time'])

        term1 = numpy.sqrt(kwargs['data']['monitor']) / kwargs['data']['monitor']
        term2 = numpy.sqrt(kwargs['data']['refl']) / kwargs['data']['refl']

        error = numpy.sqrt(term1**2 + term2**2) * (factor * (kwargs['data']['refl']) / kwargs['data']['monitor'] / kwargs['data']['dwti_dwell_time'])

        
        self.xrrdata_plus.append(factor * (kwargs['data']['refl']) / kwargs['data']['monitor'] / kwargs['data']['dwti_dwell_time'] + error)
        self.xrrdata_minus.append(factor * (kwargs['data']['refl']) / kwargs['data']['monitor'] / kwargs['data']['dwti_dwell_time'] - error)
        
        self.linedir.set_data(self.xdata, self.dirdata)
        self.linerefl.set_data(self.xdata, self.refldata)
        self.linemaxc.set_data(self.xdata, self.maxcdata)
        
        self.linexrr.set_data(self.xdata, self.xrrdata)
        self.fb.set_data(self.xdata, self.xrrdata_plus, self.xrrdata_minus)
        
        self.raw.relim()
        self.raw.autoscale_view(True,True,True)
        self.xrr.relim()
        self.xrr.autoscale_view(True,True,True)
        
        #self.figure.show()      # in case the user has closed the window
        self.figure.canvas.draw()
        self.figure.canvas.flush_events()
        
    def alignment(self, catalog=None, uid=None, motor=None, detector=None, delta=False, with_refl=False, angle=None, stub=None, folder=None):
        if catalog is None:
            print('xrr.alignment: No catalog provided')
            return
        if uid is None:
            print('xrr.alignment: No uid provided')
            return
        if motor is None:
            print('xrr.alignment: No motor provided')
            return
        if detector is None:
            print('xrr.alignment: No detector provided')
            return
        if detector.lower() in ('bicron', 'apd', 'struck'):
            detector = 'monitor'

        print(with_refl)
        data, count, x = None, 0, None
        while x is None:
            try:
                data = catalog[uid].primary['data']
                x = numpy.array(data[motor])
            except:
                pass
            if x is not None:
                break
            count += 1
            if count > 6:
                return
            this_pause = 0.1 * 2**count
            print(f"{count = }, {this_pause = }", flush=True)
            time.sleep(this_pause)

        print(f'data table looks like this: {data}')
        print(f"{motor} looks like this: {data[motor]}")
        det = detector
        if detector.lower() == 'mythen':
            if delta is False:
                det = 'mca_full'
            else:
                det = 'dir'
        elif detector.lower() == 'mca_full':
            det = det.lower()
        elif detector.lower() == 'ic0':
            det = 'I0'
        elif detector.lower() in ('monitor', 'bicron', 'ard', 'struck'):
            det = 'monitor'
        if det not in data:
            print(f'xrr.alignment: detector {det} not in data table')
            return

        print(det, motor)
        if 'dwti_dwell_time' in data:
            y = numpy.array(data[det]) / numpy.array(data['dwti_dwell_time'])
            if 'refl' in data:
                r = numpy.array(data['refl']) / numpy.array(data['dwti_dwell_time'])
        else:
            y = numpy.array(data[det])
            if 'refl' in data:
                r = numpy.array(data['refl'])

        #plt.close('all')
        fig = plt.figure()
        cid = fig.canvas.mpl_connect('button_press_event', self.interpret_click)
        
        plt.plot(x, y, label='data')
        if with_refl:
            plt.plot(x, r, label='refl')
            
        ax = plt.gca()
        ax.set_xlabel(motor)
        ax.set_ylabel(det)
        ax.set_facecolor((0.95, 0.95, 0.95))

        sigcom = float(center_of_mass(y)[0])
        frac = sigcom - int(sigcom)
        com = x[int(sigcom)] + frac*(x[int(sigcom+1)] - x[int(sigcom)])
        
        
        imax = int(numpy.argmax(y))
        peak = y[imax]
        peakpos = x[imax]

        xx = x[0:imax+1]
        yy = y[0:imax+1]
        halfheight = peak/2
        q = len(xx[yy<halfheight])
        frac = (halfheight - yy[q-1]) / (yy[q] - yy[q-1])
        left = xx[q-1] + frac*(xx[q]-xx[q-1])

        xx = x[imax+1:]
        yy = y[imax+1:]
        q = len(xx[yy>halfheight])

        ## if the peak position is too far off and the half height is
        ## not present in the scan on both sides of the peak, this
        ## next bit will fail with an IndexError because either right
        ## or left will be outside the bounds of the array.  Same
        ## could happen above at the line defining "left"
        ##
        ## immediate solution, extend the range the eta scan.
        ##
        ## long term solution, catch this error and handle it gracefully
        frac = (halfheight - yy[q-1]) / (yy[q] - yy[q-1])
        right = xx[q-1] + frac*(xx[q]-xx[q-1])

        plt.plot([left, (right+left)/2, right], [halfheight, halfheight, halfheight], label='FWHM', marker='o')

            
        ymin, ymax = ax.get_ylim()
        plt.plot([com, com], [ymin, ymax], label='CoM')
        plt.plot([peakpos], [peak], label='peak', marker='x')
        ax.legend(loc='best', shadow=True)

        fwhm = float(right - left)
        fwhm_center = left + fwhm/2

        results = {'com': float(com),
                   'fwhm': fwhm,
                   'fwhm_center': float(fwhm_center),
                   'peak': float(peak),
                   'peakpos': float(peakpos)}
        print(results)
        rkvs.set('BMM:xrd:peak_stats', str(results))
        
        report = f'''FWHM = {fwhm:.4f}, center = {fwhm_center:.4f}
center of mass = {com:.4f}  |  peak = {peak:.1f} at {peakpos:.4f}'''
        ax.set_title(report)
        print(report)
        
        if stub is not None and stub.strip() != '':
            if get_backend().lower() == 'agg':
                if angle is not None:
                    fname = os.path.join(experiment_folder(catalog, uid), folder, 'pictures', f'{stub}_{motor}_{angle}.png')
                else:
                    fname = os.path.join(experiment_folder(catalog, uid), folder, 'pictures', f'{stub}.png')
                plt.savefig(fname)
                self.logger.info(f'saved peak-shaped linescan figure {folder}/{fname}')
                #img_to_slack(fname, title='Peak analysis', measurement='line')
            

        
        
    def calibration_plot(self, catalog=None, uid=None, stub=None, motor=None, detector=None, filename=None):
        '''Swiped from an IBM supplied python file written by Koen deKeyser .
        '''
        
        etaval = float(catalog[uid].baseline['eta'].read()[0])
        fullmca = catalog[uid].primary['mythen-2_image'].read()[:,0,:].astype(int)
        
        monitor = catalog[uid].primary['monitor'].read()[:].reshape(-1,1)
        counts = fullmca / monitor

        maxvals = numpy.argmax(counts,axis=0) # find maximum number of counts that arrived in a specific detector pixel   
        two_theta = catalog[uid].primary['delta'][:]

        calibration = -(two_theta[maxvals]-2.0*etaval) # the minus sign is due to the fact that a detector at position
                                                       # two_theta, will see the beam after we rotate over -two_theta  

        weights = counts[maxvals,numpy.arange(self.mythen_channels)] # pixels with very low intensity are likely dead,
                                                                     # and will result in errors in the calibration,
                                                                     # so we ignore them by giving them a very low
                                                                     # weight in the fitting

        Yt = numpy.tan(numpy.radians(calibration))
        Xt = (numpy.arange(self.mythen_channels))

        fitfunc = lambda p, x: (x-p[1])*p[0]  # Target function
        errfunc = lambda p, x, y, weight:((fitfunc(p, x) - y)*weight)
        p0 = [1.0, 0.05]  # detector_settings.pixel_in_Bragg_Brentano] # initial guess
        p2, success = optimize.leastsq(errfunc, p0[:], args=(Xt, Yt ,weights))

        lookup_table = numpy.arctan((numpy.arange(self.mythen_channels)-p2[1])*p2[0])

        d = self.mythen_pixel_size / p2[0]

        fig = plt.figure()
        cid = fig.canvas.mpl_connect('button_press_event', self.interpret_click)
        plt.plot(numpy.arange(self.mythen_channels),calibration, label='measured')
        plt.plot(numpy.arange(self.mythen_channels),numpy.degrees(lookup_table), label='calibration')
        ax = plt.gca()
        ax.set_ylabel(motor)
        ax.set_xlabel('pixel at beam center')
        ax.set_facecolor((0.95, 0.95, 0.95))
        ax.set_title(f'Mythen calibration result\npixel 0 at {int(numpy.round(p2[1]))} | distance = {d:.3f} mm')
        ax.legend(loc='best', shadow=True)

        results = {'pixelz': float(p2[1]), 'angle_per_pixel': float(1/p2[0]), 'distance': float(d)}
        rkvs.set('BMM:xrd:mythen_calibration', str(results))

        if get_backend().lower() == 'agg':
            if stub is not None and stub != '':
                fname = os.path.join(experiment_folder(catalog, uid), 'snapshots', stub+'.png')
                fig.savefig(fname)
                self.logger.info(f'saved Mythen calibration figure {fname}')
                img_to_slack(fname, title='Mythen calibration', measurement='mythen calibration')



mythen_arraydata = EpicsSignal("XF:06BM-ES{Det-Mythen:2}image1:ArrayData", name='')
mythen_lower = (EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI1:MinX_RBV", name=''),
                EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI2:MinX_RBV", name=''),
                EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI3:MinX_RBV", name=''),
                EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI4:MinX_RBV", name=''))
mythen_size = (EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI1:SizeX_RBV", name=''),
               EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI2:SizeX_RBV", name=''),
               EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI3:SizeX_RBV", name=''),
               EpicsSignal("XF:06BM-ES{Det-Mythen:2}ROI4:SizeX_RBV", name=''))

def mythen_plot(roi=1, xmin=1, xmax=1280):
    '''
    Quick-n-dirty plot of Mythen MCA spectrum with one of the ROIs overlayed.
    '''
    fig = plt.figure()
    axes = fig.add_subplot(111)
    axes.set_xlabel('bin')
    axes.set_ylabel('counts')
    axes.set_grid(which='major', axis='both')
    axes.set_title(f'Mythen Spectrum, ROI #{roi}')

    sig = mythen_arraydata.get()
    b = numpy.arange(0, len(sig))

    plt.plot(b, sig, label='Mythen')

    roicolor = '#aaaa7f77'
    axes.set_xlim(xmin, xmax)
    axes.set_facecolor((0.95, 0.95, 0.95))
    ymin, ymax = axes.get_ylim()
    axes.add_patch(Rectangle((mythen_lower[roi-1].get(),0), mythen_size[roi-1].get(), ymax, facecolor=roicolor))


def xrr_plot(catalog, uidlist):
    if type(uidlist) is 'str':
        uidlist = [uidlist,]
    
    fig = plt.figure()
    axes = fig.add_subplot(111)
    axes.set_facecolor((0.95, 0.95, 0.95))
    axes.set_xlabel('eta (deg)')
    axes.set_ylabel('XRR')
    axes.set_title("X-ray reflectivity")
    axes.grid(which='major', axis='both')
    axes.set_yscale('log')
    
    for i,u in enumerate(uidlist):
        data = catalog[u].primary.read(['eta', 'refl', 'monitor', 'dwti_dwell_time', 'attenuator_attenuation'])
        factor = list(KNOWN_ATTENUATION[int(data['attenuator_attenuation'][i])] for i in range(0,len(data['eta'])))
        plt.plot(data['eta'], 
                 numpy.array(factor) * (data['refl'] / data['monitor']) / data['dwti_dwell_time'],
                 label=f'data #{i+1}'
        )
    axes.legend(loc='best', shadow=True)
    axes.autoscale_view(True,True,True)
