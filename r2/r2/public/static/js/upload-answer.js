// a form sent into a frame (a file upload) gets its answer as the frame's
// page: hand it to the page that sent it (uploadedimage.html, and
// validatedMultipartForm's answer)
!function() {
  var el = document.getElementById('upload-answer');
  if (!el) {
    return;
  }
  var answer = JSON.parse(el.textContent);
  if (answer.image) {
    parent.completedUploadImage.apply(parent, answer.image);
  } else {
    parent.$.handleResponse()(answer.response);
  }
}();
