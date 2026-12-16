from BMM.functions import run_report
run_report(__file__, text='BMM kafka worker')

from bmm_tools.tools.kafka import BMMKafka
kafka = BMMKafka()
kafka.end_station = 'xas'

close_plots = kafka.close_plots
