// vic: a $D018 store whose screen bits are unknown (here from the keyboard port) selects no
// screen of its own: $D018 counts as the values the program gives it (the post-boot $15), so
// $0400 is the screen and $0C00 is not
BasicUpstart2(start)
start:  lda $dc01
        and #$f1
        ora #$14
        sta $d018
        lda #$01
        sta $0400
        sta $0c00
        rts
