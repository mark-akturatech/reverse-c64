// state propagation: `add` has no RTS of its own, it runs into `show` (a tail call by fall-
// through); a call to `add` returns, so the code after it has a state; and a restart path in
// another routine jumps into the middle of the main loop, carrying its own value of `level`
BasicUpstart2(start)
        .const level = $fb
start:  lda #0
        sta level
loop:   jsr add
        lda level
        cmp #3
        bcs done
        jsr next
        jmp loop
done:   lda #0
        jsr show          // `show` is a routine of its own: `add` runs into it
        rts
add:    clc
        adc #1
show:   sta $d020
        rts
next:   inc level
        jmp loop          // into the middle of `start`
