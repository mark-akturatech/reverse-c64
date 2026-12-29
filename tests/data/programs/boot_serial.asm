// boot_serial: a fast loader's send loop that drives the serial bus itself: CLK (bit 4 of
// $DD00) toggled by an EOR of the port's own value, ATN by constant stores (load-to-run L3).
BasicUpstart2(start)
start:  sei
loop:   ldx #$08
        stx $dd00               // ATN out
        ldx #$00
        stx $dd00               // released
        lda $dd00
        eor #$10
        sta $dd00               // toggled
        jmp loop
