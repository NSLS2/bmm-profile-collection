import sys, os, termcolor, subprocess
# bmm_tools is properly handled in pixi.toml
from rich import print as cprint

_check_repo = subprocess.run(['git', 'status', '-s'], capture_output=True)
if len(_check_repo.stdout.decode('UTF8')) > 0:
    cprint('''[red1 bold reverse]
-------------------------------------------------------------------------------------
--- NOTE:                                      --------------------------------------
--- You are running bsui with uncommitted code --------------------------------------
-------------------------------------------------------------------------------------

[red1 bold reverse]''')


from BMM.user_ns import *



# def handler(signum, frame):
#     #print(f'Handling signal {signum} ({signal.Signals(signum).name}).')
#     text = termcolor.colored(f'''
# You have just hit Ctrl-z!

# This will pause the data acquisition program and return you to the
# Unix command line.

#     *** From the Unix command line, return here ***
#     ***      by entering the "fg" command       ***

# This process ID is {os.getpid()}

# If that is what you want to do, type "y" then hit enter (or simply hit enter).

# If you would like to remain in the data acquisition program, type "n" then enter.

# ''', 'red', 'on_white', attrs=['bold'])
#     PROMPT = f"[{termcolor.colored('yes', attrs=['underline'])}: y then Enter (or just Enter) ● {termcolor.colored('no', attrs=['underline'])}: n then Enter] "
#     action = input(text + 'Do you want to pause? ' + PROMPT)
#     if len(action) == 0 or action.lower() != 'n':
#         os.system('kill -18 %d'  % os.getpid())


#signal.signal(signal.SIGTSTP, handler)
