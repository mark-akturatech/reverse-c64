// call_runtime_written: a player copied in at run time from a buffer the image does not hold
// (`play` holds zeros in the image: a BRK that never returns), then called; the program goes on
// after the call. Also a call into zeros that no store reaches (`idle`): a fault path, where the
// walk still stops.
BasicUpstart2(start)
start:  ldx #0
cp:     lda $4000,x
        sta play,x
        inx
        bne cp
        lda #1
        sta $c0
        jsr play
after:  inc $d020
        lda $c0
        sta $d021
        jsr idle
gone:   inc $d021
loop:   jmp loop
idle:   .fill 4, 0
play:   .fill 16, 0
