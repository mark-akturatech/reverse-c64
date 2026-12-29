// A decruncher in front of a program: the code is copied to HOME and run there, takes the
// exclusive-or of PAYLOAD_FILE with KEY to DST (upwards) and starts it at ENTRY.
.const src = $fb
.const dst = $fd
BasicUpstart2(start)
start:  sei
        ldx #0
move:   lda unpack,x
        sta HOME,x
        inx
        cpx #unpack_end - unpack
        bne move
        jmp HOME
unpack:
.pseudopc HOME {
        lda #<payload
        sta src
        lda #>payload
        sta src + 1
        lda #<DST
        sta dst
        lda #>DST
        sta dst + 1
        ldx #>LEN
        ldy #0
next:   lda (src),y
        eor #KEY
        sta (dst),y
        iny
        bne next
        inc src + 1
        inc dst + 1
        inc $d020
        dex
        bpl next
        cli
        jmp ENTRY
}
unpack_end:
payload: PAYLOAD_FILE()
