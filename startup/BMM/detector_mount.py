from bluesky.plan_stubs import sleep, mv, mvr, null
from bluesky.plans import count

from numpy import array, sqrt, log, ceil, floor
from lmfit.models import ExponentialModel

from BMM import user_ns as user_ns_module
user_ns = vars(user_ns_module)

from BMM.user_ns.base      import RE
from BMM.user_ns.detectors import xs
from BMM.user_ns.dwelltime import dwell_time
from BMM.user_ns.motors    import xafs_x, xafs_detx, xafs_dety, xafs_detz


class DetectorMount():
    def __init__(self):
        self.low     = 150
        self.high    = 205
        self.samplex = xafs_x
        self.margin  = 15
        self.name    = 'Detector mount'
        self.x       = xafs_detx
        self.y       = xafs_dety
        self.z       = xafs_detz


    def where(self):
        #print("%s:" % self.name.upper())
        text =  f"      Detctor X   = {self.x.position:7.3f} mm\n"
        text += f"      Detctor Y   = {self.y.position:7.3f} mm\n"
        text += f"      Detctor Z   = {self.z.position:7.3f} mm"
        return text
    def wh(self):
        boxedtext(self.where(), title=self.name, color='cyan')

    def far(self):
        yield from mv(self.x, self.high)

    def near(self):
        yield from mv(self.motor, self.low)

    def tweak(self, val):
        yield from mvr(self.motor, val)
        
    def is_close(self):
        if (self.motor.position - self.low < 10):
            return True
        else:
            return False
        
    def separation(self):
        return(self.motor.position - self.samplex.position)
    


import time
from BMM.logging import BMM_msg_hook
from bmm_tools.tools.messages import go_msg, whisper


def predict_detector_position(datatable=None, target=20500):
    dt = array(datatable)
    mod    = ExponentialModel()
    prediction = []
    for i in range(1,5):
        signal = dt[:,i]
        pars   = mod.guess(signal, x=dt[:,0])
        out    = mod.fit(signal, pars, x=dt[:,0])
        #out.plot()
        #whisper(out.fit_report(min_correl=0))
        amp = out.params['amplitude']
        tau = out.params['decay']
        prediction.append(ceil(tau * log(amp/target)))
    #go_msg(f'predictions are {prediction}')
    return prediction

def find_detector_position(start=205, inttime=0.1, verbose=True):
    RE.msg_hook = None

    # if step == 0:
    #     step = -5
    # if step > 0:
    #     step = -1 * step
    step = 5
    factor = 1/inttime
    toomuch = 205000. / factor
    description = 'optimized'

    datatable = []
    
    yield from mv(xafs_detx, start)
    yield from mv(dwell_time, inttime)

    yield from mv(xs.cam.acquire, 1)
    time.sleep(0.25)
    ocrs = [float(xs.channel01.mcaroi16.total_rbv.get()),
            float(xs.channel02.mcaroi16.total_rbv.get()),
            float(xs.channel03.mcaroi16.total_rbv.get()),
            float(xs.channel04.mcaroi16.total_rbv.get())]
    datatable.append([xafs_detx.position, *ocrs])
    if verbose:
        print(' xafs_detx  OCR 1     OCR 2     OCR 3     OCR 4   target      predictions')
        print('=======================================================================================')
        print(f' {xafs_detx.position:5.1f}   {ocrs[0]:8.1f}  {ocrs[1]:8.1f}  {ocrs[2]:8.1f}  {ocrs[3]:8.1f}  {toomuch}')
    
    while all(y < toomuch for y in ocrs):
        if xafs_detx.position - xafs_detx.llm.get() < 10:
            step = -1
        elif xafs_detx.position - xafs_detx.llm.get() < 30:
            step = -2
        elif xafs_detx.position - xafs_detx.llm.get() < 80:
            step = -5
        else:
            step = -10
            
        if xafs_detx.position + step < xafs_detx.llm.get():
            description = 'closest possible'
            whisper(f'the next step would go below the xafs_detx soft limit ({xafs_detx.llm.get()})')
            break
        yield from mvr(xafs_detx, step)

        yield from mv(xs.cam.acquire, 1)
        time.sleep(1.5*inttime)
        ocrs = [float(xs.channel01.mcaroi16.total_rbv.get()),
                float(xs.channel02.mcaroi16.total_rbv.get()),
                float(xs.channel03.mcaroi16.total_rbv.get()),
                float(xs.channel04.mcaroi16.total_rbv.get())]
        datatable.append([xafs_detx.position, *ocrs])
        if verbose:
            if len(datatable) > 5:
                predictions = predict_detector_position(datatable, toomuch)
                print(f' {xafs_detx.position:5.1f}   {ocrs[0]:8.1f}  {ocrs[1]:8.1f}  {ocrs[2]:8.1f}  {ocrs[3]:8.1f}  {toomuch}  {predictions[0]}  {predictions[1]}  {predictions[2]}  {predictions[3]}')
            else:
                print(f' {xafs_detx.position:5.1f}   {ocrs[0]:8.1f}  {ocrs[1]:8.1f}  {ocrs[2]:8.1f}  {ocrs[3]:8.1f}  {toomuch}')

            
    if verbose:
        yield from mv(dwell_time, 1.0)
        #yield from mv(xs.total_points, 1)
        #yield from count([xs], 1)
        #yield from sleep(0.25)
        #xs.table()
        #xs.plot(add=True)
        xs.measure_xrf(doplot=False)
        whisper('make a plot with: xs.plot()')

        
    yield from mv(dwell_time, 0.5)
    RE.msg_hook = BMM_msg_hook
    print(f'\nfound {description} detector position at ' + go_msg(f'{xafs_detx.position:5.1f}'))
    #yield from resting_state_plan()
    return xafs_detx.position
