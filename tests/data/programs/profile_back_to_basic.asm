// run profile: a program that sets the border and returns to BASIC. At READY the `keys` script's
// RETURN runs the interpreter, which goes through CHRGET at $0073, code the boot put there
BasicUpstart2(start)
start:  inc $d020
        rts
