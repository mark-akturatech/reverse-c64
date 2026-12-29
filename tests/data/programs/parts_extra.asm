// parts_extra: a separate program on the parts disk that nothing loads (a BASIC SYS line).
BasicUpstart2(start)
start:  inc $d020
        jmp start
