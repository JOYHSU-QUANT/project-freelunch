import sys

from freelunch.admin.commands import main
from freelunch.clock import SystemUtcClock

sys.exit(main(sys.argv[1:], SystemUtcClock()))
