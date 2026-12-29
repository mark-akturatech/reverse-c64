// call_zeros_wild (a snapshot, other RAM zeros): the program stores through a pointer it reads
// from the keyboard port, so the store may land anywhere, then calls $3000, which holds zeros in
// the snapshot: code the program writes before it calls it. It goes on after the call.
* = $0810
start:  lda $dc01
        sta $fb
        lda $dc00
        sta $fc
        ldy #0
        lda #$60
        sta ($fb),y
        jsr $3000
after:  inc $d020
loop:   jmp loop
