// accessors (pointer_store) and memory_roles: the caller sets the destination pointer from a
// table and moves it on by 64 between calls; the routine copies one frame through it. No
// sprite pointer names the area, so the role is a guess, and with it the kind of the frames
BasicUpstart2(start)
.label src = $fb
.label dst = $fd
start:  ldx #0
        lda areas
        sta dst
        lda areas+1
        sta dst+1
next:   jsr copy
        lda dst
        clc
        adc #64
        sta dst
        bcc !+
        inc dst+1
!:      inx
        cpx #3
        bne next
        rts
copy:   lda frame_lo,x
        sta src
        lda frame_hi,x
        sta src+1
        ldy #0
!:      lda (src),y
        sta (dst),y
        iny
        cpy #63
        bne !-
        rts
areas:  .word $3000
frame_lo: .byte <f0, <f1, <f2
frame_hi: .byte >f0, >f1, >f2
f0:     .fill 63, <(i * 5 + 1)
f1:     .fill 63, <(i * 7 + 2)
f2:     .fill 63, <(i * 11 + 3)
tail:   .byte 0
