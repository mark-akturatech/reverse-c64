// vic_bank_only: VIC bank switches through $DD00 that change only bits 0 and 1: the port read
// and masked (AND #$FC / ORA #$02), and a constant that keeps the serial bits the port holds
// after the boot ($97): neither drives the serial bus (load-to-run L3).
BasicUpstart2(start)
start:  lda $dd00
        and #$fc
        ora #$02
        sta $dd00
        lda #$94
        sta $dd00
loop:   jmp loop
