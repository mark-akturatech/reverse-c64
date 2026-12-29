// smc: the operand of a JSR is patched before it runs; the patched call resolves
BasicUpstart2(start)
start:  lda #<worker
        sta call+1
        lda #>worker
        sta call+2
call:   jsr $0000
        rts
worker: inc $d020
        rts
