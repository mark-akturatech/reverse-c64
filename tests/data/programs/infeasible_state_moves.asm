// state: CLC / BCC after a call through a pointer; the callee, found in round 2, changes what
// is known at the branch (`flag`), but the arm is infeasible all along
BasicUpstart2(start)
start:  lda #<sub
        sta ptr
        lda #>sub
        sta ptr+1
        lda #$01
        sta flag
        jsr call
        clc
        bcc done
        .byte $ff
done:   rts
call:   jmp (ptr)
sub:    lda #$02
        sta flag
        rts
flag:   .byte 0
ptr:    .word 0
