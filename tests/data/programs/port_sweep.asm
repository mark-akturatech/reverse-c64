// state: a store that sweeps the zero page (`STA $10,X` with X unknown) is taken not to hit
// the CPU port, so the port is still known behind it
BasicUpstart2(start)
start:  lda #$36
        sta $01
        ldx $dc01
        lda #0
        sta $10,x
after:  lda $d012
        sta $0400
        rts
